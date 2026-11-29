(function () {
  'use strict';
  var data = null, busy = false, generation = 0;
  function el(id) { return document.getElementById(id); }
  function node(tag, text, cls) { var n = document.createElement(tag); n.textContent = text; if (cls) n.className = cls; return n; }
  async function api(url, options) {
    var response = await fetch(url, Object.assign({credentials:'same-origin'}, options || {}));
    var body = await response.json();
    if (!response.ok) throw new Error(typeof body.detail === 'string' ? body.detail : 'Request failed');
    return body;
  }
  function status(message, error) { el('termStatus').textContent = message; el('termStatus').className = 'status-line' + (error ? ' error' : ''); }
  function setHorizon(start, wanted) {
    var select = el('termHorizon'); select.replaceChildren();
    for (var i = 1; i <= 9 - start; i++) {
      var opt = node('option', i + (i === 1 ? ' semester' : ' semesters')); opt.value = i; select.appendChild(opt);
    }
    select.value = Math.min(wanted || 3, 9 - start);
  }
  function courseInfo(code) {
    return data.courses.find(function(c) { return c.code === code; }) || {code:code, name:'No longer in curriculum', credits:0};
  }
  async function saveCourses(semester, courses) {
    if (busy) return false;
    busy = true;
    try {
      await api('/api/student/term-planner/' + semester, {method:'PUT', headers:{'Content-Type':'application/json'}, body:JSON.stringify({courses:courses})});
      await load(); status('Semester ' + semester + ' saved.', false); return true;
    } catch (error) { status(error.message, true); el('suggestionsStatus').textContent = error.message; return false; }
    finally { busy = false; }
  }
  function courseRow(course, planned, semester, current) {
    var row = node('div', '', 'req-row term-course-row');
    var dot = node('span', '', 'req-status-dot ' + (planned ? 'planned' : 'available'));
    dot.setAttribute('aria-hidden', 'true'); row.appendChild(dot);
    var copy = node('div', '', 'req-course-copy');
    copy.appendChild(node('span', course.code + ' · ' + course.name, 'req-name'));
    if (!planned) {
      var missing = course.prerequisites.filter(function(p) { return p.status === 'missing'; }).map(function(p) { return p.code; });
      var earlier = course.prerequisites.filter(function(p) { return p.status === 'planned_earlier'; }).map(function(p) { return p.code; });
      var progress = course.prerequisites.filter(function(p) { return p.status === 'in_progress'; }).map(function(p) { return p.code; });
      var details = 'Fulfills: ' + course.requirements.join('; ') + (course.semester ? '' : ' · semester not specified');
      if (missing.length) details += ' · Missing prerequisite: ' + missing.join(', ');
      if (earlier.length) details += ' · Requires planned course: ' + earlier.join(', ');
      if (progress.length) details += ' · Requires successful completion: ' + progress.join(', ');
      copy.appendChild(node('span', details, 'req-prereqs' + (missing.length ? ' blocked' : '')));
    }
    row.appendChild(copy);
    row.appendChild(node('span', (course.credits || 0) + ' ECTS', 'req-credits'));
    var button = node('button', planned ? 'Remove' : 'Add', 'registration-action'); button.type = 'button';
    button.setAttribute('aria-label', (planned ? 'Remove ' : 'Add ') + course.code + (planned ? ' from' : ' to') + ' semester ' + semester);
    button.addEventListener('click', function() {
      var next = planned ? current.filter(function(c) { return c !== course.code; }) : current.concat([course.code]);
      saveCourses(semester, next);
    });
    row.appendChild(button); return row;
  }
  async function loadProjections() {
    var start = Number(el('termStart').value), count = Number(el('termHorizon').value), requestGeneration = ++generation;
    var result = await api('/api/student/term-projections?start=' + start + '&count=' + count);
    if (requestGeneration !== generation) return;
    var box = el('termProjections'); box.replaceChildren();
    box.appendChild(node('p', result.notice, 'semester-note'));
    result.semesters.forEach(function(term) {
      var section = node('section', '', 'req-category term-semester');
      section.appendChild(node('h3', 'Semester ' + term.semester, 'req-category-title'));
      var suggestions = term.suggestions;
      var planned = node('div', '', 'term-course-group');
      planned.appendChild(node('h4', 'Planned courses · ' + term.courses.length, 'term-group-title'));
      if (!term.courses.length) planned.appendChild(node('p', 'No courses planned yet.', 'semester-note'));
      term.courses.forEach(function(code) { planned.appendChild(courseRow(courseInfo(code), true, term.semester, term.courses)); });
      var available = node('div', '', 'term-course-group term-available');
      available.appendChild(node('h4', 'Available to add · ' + suggestions.length, 'term-group-title'));
      if (!suggestions.length) available.appendChild(node('p', 'No suggestions available for this semester.', 'semester-note'));
      suggestions.forEach(function(course) { available.appendChild(courseRow(course, false, term.semester, term.courses)); });
      section.append(planned, available);
      box.appendChild(section);
    });
  }
  function renderRecommendations(result) {
    var box = el('termRecommendations'); box.replaceChildren();
    box.appendChild(node('p', result.notice, 'semester-note'));
    if (!result.suggestions.length) box.appendChild(node('p', 'No eligible courses with open sections found. Check your curriculum and prerequisites.', 'draft-empty'));
    result.suggestions.forEach(function(c) {
      var card = node('div', '', 'draft-item');
      card.appendChild(node('strong', c.code + ' · ' + c.name));
      card.appendChild(node('p', 'Why suggested: ' + c.reason, 'semester-note'));
      card.appendChild(node('p', c.credits + ' ECTS · ' + c.open_pairs + ' open section pair(s)' + (c.semester ? ' · curriculum semester ' + c.semester : '') + (c.planned ? ' · already planned' : ''), 'semester-note'));
      card.appendChild(node('p', 'Fulfills: ' + c.requirements.join('; '), 'semester-note'));
      if (c.prerequisites.some(function(p){return p.status === 'in_progress';})) card.appendChild(node('p', 'Requires successful completion of an in-progress prerequisite.', 'semester-note'));
      var add = node('button', 'Add to semester ' + result.term.upcoming_semester, 'registration-action'); add.type = 'button'; add.disabled = c.planned;
      add.addEventListener('click', async function() {
        var semester = result.term.upcoming_semester, plan = data.plans.find(function(p) { return p.semester === semester; });
        if (semester < 1 || semester > 8) { el('suggestionsStatus').textContent = 'The upcoming semester is outside the supported planner range.'; return; }
        if (await saveCourses(semester, (plan ? plan.courses : []).concat([c.code]))) {
          el('termStart').value = semester;
          setHorizon(semester, Number(el('termHorizon').value));
          await loadProjections();
          el('tabTermPlanBtn').click();
        }
      });
      card.appendChild(add); box.appendChild(card);
    });
  }
  async function load() {
    var results = await Promise.all([api('/api/student/term-planner'), api('/api/student/recommendations')]);
    data = results[0]; var startSelect = el('termStart'), previous = Number(startSelect.value), horizon = Number(el('termHorizon').value);
    var initial = Math.max(1, Math.min(8, Number(data.term.upcoming_semester) || 1));
    startSelect.replaceChildren();
    for (var i = 1; i <= 8; i++) { var option = node('option', 'Semester ' + i); option.value = i; startSelect.appendChild(option); }
    startSelect.value = previous >= 1 && previous <= 8 ? previous : initial;
    setHorizon(Number(startSelect.value), horizon || 3);
    renderRecommendations(results[1]);
    await loadProjections();
    el('suggestionsStatus').textContent = '';
  }
  function safeLoad() { load().catch(function(error) { status(error.message, true); el('suggestionsStatus').textContent = error.message; }); }
  el('termStart').addEventListener('change', function() {
    setHorizon(Number(this.value), Number(el('termHorizon').value));
    if (data) loadProjections().catch(function(error) { status(error.message, true); });
  });
  el('termHorizon').addEventListener('change', function() { if (data) loadProjections().catch(function(error) { status(error.message, true); }); });
  el('tabTermPlanBtn').addEventListener('click', function() { if (!data) safeLoad(); });
  el('tabSuggestionsBtn').addEventListener('click', function() { if (!data) safeLoad(); });
  el('suggestionsOpenPlanner').addEventListener('click', function() { el('tabTermPlanBtn').click(); });
  window.addEventListener('auth:ready', function() { generation++; data = null; });
  window.addEventListener('auth:logout', function() { generation++; data = null; el('termProjections').replaceChildren(); el('termRecommendations').replaceChildren(); });
}());
