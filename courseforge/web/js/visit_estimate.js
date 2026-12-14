/* visit_estimate.js: "about 12 minutes" next to the buttons that start a long
   job (Get this course ready, Get them ready). visit.js calls
   Studio.visit.estimate and shows whatever text comes back; an empty string
   leaves the hint blank, so any failure here is silent. Reads only this
   computer; never Canvas. */
(function () {
  'use strict';
  window.Studio = window.Studio || {};
  const EXT = (Studio.visit = Studio.visit || {});

  EXT.estimate = async ({ course_ids, fix_pdfs } = {}) => {
    try {
      const ids = (course_ids || []).map(String).filter(Boolean);
      if (!ids.length) return '';
      const out = await api('/visit/estimate', { body: { course_ids: ids, fix_pdfs: fix_pdfs !== false } });
      return (out && typeof out.text === 'string') ? out.text : '';
    } catch (_) {
      return '';
    }
  };
})();
