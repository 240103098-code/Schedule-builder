import unittest
from copy import deepcopy
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient
from sqlalchemy import Column, Integer, String, create_engine
from sqlalchemy.orm import declarative_base, sessionmaker
from conflict_resolver import install_conflict_resolver
from registration_service import install_registration
from waitlist_service import WaitlistService
from term_planner import install_term_planner
from test_degree_gaps import STUDENT_CURRICULUM, course, offered


class TermPlannerTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://', connect_args={'check_same_thread':False}, poolclass=__import__('sqlalchemy').pool.StaticPool)
        base = declarative_base()
        class User(base):
            __tablename__ = 'users'
            id = Column(Integer, primary_key=True)
            name = Column(String)
            email = Column(String)
            email_verified = Column(Integer, default=1)
        self.sessions = sessionmaker(bind=self.engine)
        self.curriculum = deepcopy(STUDENT_CURRICULUM)
        self.curriculum['categories'][1]['required'].append(
            course('CSS 304', 5, semester=4, prerequisites=[{'code':'CSS 201'}], schedule=offered('CSS 304')))
        catalog = deepcopy(self.curriculum)
        catalog['categories'][1]['required'].append(course('UNRELATED 101', 5, semester=4, schedule=offered('UNRELATED 101')))
        waitlists = WaitlistService(base, self.sessions, User, catalog, academic=True)
        self.waitlists = waitlists
        app = FastAPI()
        def get_user(request: Request):
            if not request.headers.get('X-Test-User'):
                raise HTTPException(401, 'Login required')
            with self.sessions() as db:
                return db.get(User, int(request.headers['X-Test-User']))
        registration = install_registration(app, base, waitlists, get_user, catalog)
        resolver = install_conflict_resolver(app, base, waitlists, registration, get_user, catalog)
        install_term_planner(app, base, self.sessions, registration, resolver, get_user, lambda db, uid: (self.curriculum, 'uploaded'))
        with self.sessions.begin() as db:
            db.add_all([User(id=i, name='Test', email=f'{i}@example.test') for i in (1, 2, 3)])
            db.add_all([registration.Profile(user_id=i, role=role, department='CS') for i, role in [(1, 'student'), (2, 'student'), (3, 'advisor')]])
        self.client = TestClient(app)

    def tearDown(self):
        self.client.close()
        self.engine.dispose()

    def request(self, method, path, user=1, **kwargs):
        return self.client.request(method, '/api/student/' + path, headers={'X-Test-User':str(user)}, **kwargs)

    def test_persistence_privacy_and_validation(self):
        self.assertEqual(self.request('PUT', 'term-planner/4', json={'courses':['CSS 301']}).status_code, 200)
        self.assertEqual(self.request('PUT', 'term-planner/5', json={'courses':['CSS 303']}).status_code, 200)
        plans = self.request('GET', 'term-planner').json()['plans']
        self.assertEqual([(p['semester'], p['courses']) for p in plans], [(4, ['CSS 301']), (5, ['CSS 303'])])
        self.assertEqual(self.request('GET', 'term-planner', user=2).json()['plans'], [])
        self.assertEqual(self.request('GET', 'term-planner', user=3).status_code, 403)
        self.assertEqual(self.request('PUT', 'term-planner/6', json={'courses':['CSS 301']}).status_code, 409)
        self.assertEqual(self.request('PUT', 'term-planner/6', json={'courses':['CSS 101']}).status_code, 422)
        self.assertEqual(self.request('PUT', 'term-planner/9', json={'courses':[]}).status_code, 422)
        self.assertEqual(self.request('PUT', 'term-planner/4', json={'courses':[]}).status_code, 200)
        self.assertEqual(self.request('GET', 'term-planner').json()['plans'][0]['courses'], [])

    def test_suggestions_are_missing_open_and_prerequisite_ready(self):
        response = self.request('GET', 'recommendations').json()
        codes = {s['code']:s for s in response['suggestions']}
        self.assertIn('CSS 301', codes)
        self.assertIn('CSS 304', codes)
        self.assertNotIn('CSS 303', codes)  # projected for a later semester
        self.assertNotIn('CSS 302', codes)  # missing prerequisite
        self.assertNotIn('MDE 201', codes)  # full
        self.assertNotIn('CSS 101', codes)  # completed
        self.assertNotIn('UNRELATED 101', codes)  # catalog course outside the student's degree
        self.assertTrue(codes['CSS 301']['requirements'])
        self.assertIn('Fulfills a missing requirement', codes['CSS 301']['reason'])
        self.assertIn('upcoming semester', codes['CSS 301']['reason'])
        self.assertIn('in progress', codes['CSS 304']['reason'])
        self.assertEqual(response['term']['upcoming_semester'], 4)
        self.request('PUT', 'term-planner/4', json={'courses':['CSS 301']})
        self.assertTrue(next(s for s in self.request('GET', 'recommendations').json()['suggestions'] if s['code'] == 'CSS 301')['planned'])

    def test_multiple_semester_projections_use_saved_plans_for_prerequisites(self):
        response = self.request('GET', 'term-projections?start=4&count=3')
        self.assertEqual(response.status_code, 200)
        self.assertEqual([s['semester'] for s in response.json()['semesters']], [4, 5, 6])
        fourth = response.json()['semesters'][0]
        course = next(c for c in fourth['suggestions'] if c['code'] == 'CSS 302')
        self.assertEqual(course['prerequisites'][0]['status'], 'missing')
        self.assertFalse(any(c['code'] == 'CSS 302' for c in response.json()['semesters'][1]['suggestions']))
        self.assertEqual(self.request('PUT', 'term-planner/3', json={'courses':['CSS 401']}).status_code, 200)
        response = self.request('GET', 'term-projections?start=4&count=3').json()
        self.assertEqual(response['semesters'][0]['courses'], [])
        course = next(c for c in response['semesters'][0]['suggestions'] if c['code'] == 'CSS 302')
        self.assertEqual(course['prerequisites'][0]['status'], 'planned_earlier')
        self.assertFalse(any(c['code'] == 'CSS 401' for term in response['semesters'] for c in term['suggestions']))
        self.assertEqual(self.request('GET', 'term-projections?start=7&count=3').status_code, 422)
        self.assertEqual(self.request('GET', 'term-projections?start=1&count=8').status_code, 200)
        self.assertEqual(self.request('GET', 'term-projections?start=1&count=9').status_code, 422)
        self.assertEqual(self.request('GET', 'term-projections?start=4', user=3).status_code, 403)

    def test_saving_and_editing_a_tentative_plan_preserves_confirmed_enrollment(self):
        with self.sessions.begin() as db:
            db.add(self.waitlists.Enrollment(term=self.waitlists.term, user_id=1, course='CSS 201',
                lecture='CSS 201.01', practice='CSS 201.02', meetings=[{'day_of_week':1, 'start_time':'09:00', 'end_time':'10:00'}],
                status='enrolled', enrolled_at=123))
        def snapshot():
            with self.sessions() as db:
                return [(e.term, e.user_id, e.course, e.lecture, e.practice, e.meetings, e.status, e.enrolled_at)
                        for e in db.query(self.waitlists.Enrollment).order_by(self.waitlists.Enrollment.id).all()]
        before = snapshot()
        self.assertEqual(self.request('PUT', 'term-planner/4', json={'courses':['CSS 301']}).status_code, 200)
        self.assertEqual(self.request('GET', 'term-planner').json()['plans'][0]['courses'], ['CSS 301'])
        self.assertEqual(self.request('PUT', 'term-planner/4', json={'courses':['CSS 304']}).status_code, 200)
        self.assertEqual(self.request('GET', 'term-planner').json()['plans'][0]['courses'], ['CSS 304'])
        self.assertEqual(snapshot(), before)


if __name__ == '__main__':
    unittest.main()
