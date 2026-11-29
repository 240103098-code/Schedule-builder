(function(global){
  'use strict';
  function buildEvents(data, lectureId, practiceId){
    var sections = new Map(data.sections.map(function(section){ return [section.section, section]; }));
    var entries = new Map();
    function add(id, state, label){
      if(sections.has(id)) entries.set(id, {state:state, label:label});
    }
    (data.waitlists || []).forEach(function(entry){
      if(entry.status !== 'waiting' && entry.status !== 'blocked') return;
      var label = entry.status === 'blocked' ? 'Waitlist · Blocked' : 'Waitlist';
      if(entry.position != null) label += ' · #' + entry.position;
      if(entry.reason) label += ' · ' + entry.reason;
      [entry.lecture, entry.practice].forEach(function(id){ add(id, 'waitlisted', label); });
    });
    (data.enrollments || []).forEach(function(entry){
      [entry.lecture, entry.practice].forEach(function(id){ add(id, 'enrolled', 'Enrolled'); });
    });
    [lectureId, practiceId].forEach(function(id){
      if(!entries.has(id)) add(id, 'selected', 'Selected');
    });
    var events = [];
    entries.forEach(function(entry, id){
      var section = sections.get(id);
      var selected = id === lectureId || id === practiceId;
      (section.meetings || []).forEach(function(meeting){
        events.push({
          day:['Mon','Tue','Wed','Thu','Fri','Sat','Sun'][meeting.day_of_week - 1],
          start:meeting.start_time, end:meeting.end_time, week_pattern:meeting.week_pattern,
          name:section.name, section:id, type:section.parent ? 'practice' : 'lecture',
          color:entry.state === 'enrolled' ? '#bce8d1' : entry.state === 'waitlisted' ? '#ffe0b2' : '#f6c344',
          registration_status:entry.state,
          registration_label:entry.label + (selected && entry.state !== 'selected' ? ' · Selected' : ''),
          quota:section.quota, available:section.available
        });
      });
    });
    return events;
  }
  global.WaitlistCalendar = {buildEvents:buildEvents};
})(typeof window === 'undefined' ? globalThis : window);
