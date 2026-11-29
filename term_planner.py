"""Student-owned multi-semester course plans and explainable gap suggestions."""
import time
from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import Column, ForeignKey, Integer, JSON, UniqueConstraint
from degree_gaps import build_audit, completed, in_progress, slot_semester


class PlanInput(BaseModel):
    courses: list[str] = Field(default_factory=list, max_length=40)


def projected_semesters(course):
    """Semester estimates from the curriculum, not confirmed future offerings."""
    values = {course.get('semester'), course.get('selected_semester')}
    values.update(slot_semester(slot) for slot in course.get('eligible_slots') or [])
    return {value for value in values if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 8}


def install_term_planner(app, base, sessions, registration, resolver, get_user, load_curriculum):
    class TermPlan(base):
        __tablename__ = 'student_term_plans'
        id = Column(Integer, primary_key=True)
        user_id = Column(Integer, ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
        semester = Column(Integer, nullable=False)
        courses = Column(JSON, nullable=False)
        updated_at = Column(Integer, nullable=False)
        __table_args__ = (UniqueConstraint('user_id', 'semester'),)

    base.metadata.create_all(bind=sessions.kw['bind'])

    def context(db, user_id):
        registration.require_student(db, user_id)
        curriculum, source = load_curriculum(db, user_id)
        audit = build_audit(curriculum)
        return audit, source

    def semester_ok(semester):
        if not 1 <= semester <= 8:
            raise HTTPException(422, 'Semester must be between 1 and 8.')

    @app.get('/api/student/term-planner')
    def planner(user=Depends(get_user)):
        with sessions() as db:
            audit, source = context(db, user.id)
            plans = db.query(TermPlan).filter_by(user_id=user.id).order_by(TermPlan.semester).all()
            courses = []
            for code, course in sorted(audit['courses'].items()):
                if course.get('kind') == 'requisite':
                    continue
                courses.append({'code':code, 'name':course.get('name') or code, 'credits':course.get('credits') or 0,
                                'semesters':sorted(projected_semesters(course)),
                                'completed':completed(course), 'in_progress':in_progress(course)})
            return {'term':audit['term'], 'curriculum_source':source, 'courses':courses,
                    'plans':[{'semester':p.semester, 'courses':p.courses, 'updated_at':p.updated_at} for p in plans]}

    @app.put('/api/student/term-planner/{semester}')
    def save_plan(semester: int, payload: PlanInput, user=Depends(get_user)):
        semester_ok(semester)
        with sessions.begin() as db:
            audit, _ = context(db, user.id)
            codes = [code.strip().upper() for code in payload.courses]
            if any(not code or code not in audit['courses'] or audit['courses'][code].get('kind') == 'requisite' for code in codes):
                raise HTTPException(422, 'Every course must belong to your curriculum.')
            if len(set(codes)) != len(codes):
                raise HTTPException(422, 'A course cannot appear twice in a semester.')
            if any(completed(audit['courses'][code]) or in_progress(audit['courses'][code]) for code in codes):
                raise HTTPException(422, 'Completed or in-progress courses cannot be added to a future plan.')
            others = db.query(TermPlan).filter(TermPlan.user_id == user.id, TermPlan.semester != semester).all()
            if any(set(codes).intersection(plan.courses) for plan in others):
                raise HTTPException(409, 'A course is already planned in another semester. Remove it there first.')
            plan = db.query(TermPlan).filter_by(user_id=user.id, semester=semester).first()
            if not plan:
                plan = TermPlan(user_id=user.id, semester=semester, courses=[], updated_at=0)
                db.add(plan)
            plan.courses = codes
            plan.updated_at = int(time.time())
            return {'semester':semester, 'courses':codes, 'updated_at':plan.updated_at}

    @app.get('/api/student/recommendations')
    def recommendations(user=Depends(get_user)):
        with sessions() as db:
            audit, source = context(db, user.id)
            board = resolver.seat_board(db)
            planned = {code for p in db.query(TermPlan).filter_by(user_id=user.id).all() for code in p.courses}
            courses = audit['courses']
            upcoming = audit['term']['upcoming_semester']
            suggestions = {}
            for requirement in audit['requirements']:
                if requirement['status'] != 'missing':
                    continue
                for code in requirement['candidates']:
                    course = courses.get(code, {})
                    if completed(course) or in_progress(course):
                        continue
                    # Only offer courses assigned to the upcoming curriculum semester;
                    # currently published section data alone is not a future-term catalog.
                    if upcoming not in projected_semesters(course):
                        continue
                    if requirement['kind'] == 'slot' and requirement.get('semester') != upcoming:
                        continue
                    prerequisites = []
                    for prerequisite in course.get('prerequisites') or []:
                        target = courses.get(str(prerequisite.get('code') or '').upper())
                        state = 'met' if completed(target) else 'in_progress' if in_progress(target) else 'missing'
                        prerequisites.append({'code':prerequisite.get('code') or '', 'status':state})
                    offering = resolver.offering(board, code)
                    if not offering['offered'] or not offering['open_pairs'] or any(p['status'] == 'missing' for p in prerequisites):
                        continue
                    if code not in suggestions:
                        semester = upcoming
                        suggestions[code] = {'code':code, 'name':course.get('name') or code,
                            'credits':course.get('credits') or 0, 'semester':semester, 'planned':code in planned,
                            'open_pairs':offering['open_pairs'], 'prerequisites':prerequisites, 'requirements':[]}
                    suggestions[code]['requirements'].append(requirement['label'])
            result = sorted(suggestions.values(), key=lambda c: (c['planned'],
                abs((c['semester'] or upcoming) - upcoming), c['code']))
            for suggestion in result:
                reasons = ['Fulfills a missing requirement: ' + suggestion['requirements'][0]]
                if suggestion['semester'] == upcoming:
                    reasons.append('recommended in your upcoming semester')
                if suggestion['prerequisites']:
                    reasons.append('prerequisites are met or in progress')
                reasons.append('open sections are available now')
                suggestion['reason'] = '; '.join(reasons) + '.'
            return {'term':audit['term'], 'curriculum_source':source, 'suggestions':result,
                    'notice':'Recommendations use projected curriculum semesters and current section inventory. Future offerings and prerequisite completion are not guaranteed.'}

    @app.get('/api/student/term-projections')
    def projections(start: int, count: int = 3, user=Depends(get_user)):
        semester_ok(start)
        if count < 1 or count > 8 or start + count - 1 > 8:
            raise HTTPException(422, 'Choose semesters within the range 1–8.')
        with sessions() as db:
            audit, _ = context(db, user.id)
            courses = audit['courses']
            plans = db.query(TermPlan).filter_by(user_id=user.id).all()
            planned = {code: plan.semester for plan in plans for code in plan.courses}
            covered = set()
            for code, plan_semester in sorted(planned.items(), key=lambda item: (item[1], item[0])):
                eligible = [r for r in audit['requirements'] if r['status'] == 'missing'
                            and r['id'] not in covered and code in r['candidates']]
                eligible.sort(key=lambda r: (r.get('semester') != plan_semester, r.get('semester') or 99, r['id']))
                if eligible:
                    covered.add(eligible[0]['id'])
            projections = []
            for semester in range(start, start + count):
                candidates = {}
                for requirement in audit['requirements']:
                    if requirement['status'] != 'missing':
                        continue
                    # A planned elective can cover only one slot; do not suggest its alternatives for that slot.
                    if requirement['id'] in covered:
                        continue
                    for code in requirement['candidates']:
                        course = courses.get(code, {})
                        if code in planned or completed(course) or in_progress(course):
                            continue
                        if semester not in projected_semesters(course):
                            continue
                        if requirement['kind'] == 'slot' and requirement.get('semester') != semester:
                            continue
                        target = semester
                        prerequisites = []
                        for prerequisite in course.get('prerequisites') or []:
                            pcode = str(prerequisite.get('code') or '').strip().upper()
                            dependency = courses.get(pcode)
                            state = ('met' if completed(dependency) else 'in_progress' if in_progress(dependency)
                                     else 'planned_earlier' if planned.get(pcode, 99) < semester else 'missing')
                            prerequisites.append({'code':pcode, 'status':state})
                        if code not in candidates:
                            candidates[code] = {'code':code, 'name':course.get('name') or code,
                                'credits':course.get('credits') or 0, 'semester':target,
                                'requirements':[], 'prerequisites':prerequisites}
                        candidates[code]['requirements'].append(requirement['label'])
                suggestions = sorted(candidates.values(), key=lambda c: (
                    c['semester'] != semester,
                    any(p['status'] == 'missing' for p in c['prerequisites']),
                    abs((c['semester'] or semester) - semester), c['code']))
                projections.append({'semester':semester,
                    'courses':next((p.courses for p in plans if p.semester == semester), []),
                    'suggestions':suggestions})
            return {'term':audit['term'], 'semesters':projections,
                    'notice':'Curriculum semesters are projections, not confirmed offerings. Plans do not register you; verify prerequisites and the published timetable.'}

    return TermPlan
