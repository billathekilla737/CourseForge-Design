/* buildout_repair.js: "Fix them" on the Write step of Build a whole course.

   When pieces do not pass the checks, a box says how many and offers one
   button that fixes them one after another as one job, the same fix as
   "Fix what the checks found" on a draft: only what can be fixed without
   changing a word a reader sees. A piece changed by hand only gets the fixes
   that need no Claude. The job can be stopped; what is fixed stays fixed.
   Afterwards the box reports, per piece, what was fixed, what is still to do
   and which piece to open. Nothing is sent to Canvas.

   Plugs in through Studio.buildout.writeExtras (docs/BUILDOUT-EXTENSIONS.md). */
(function () {
  'use strict';

  window.Studio = window.Studio || {};
  Studio.buildout = Studio.buildout || {};
  Studio.buildout.writeExtras = Studio.buildout.writeExtras || [];
  S.buildoutRepair = S.buildoutRepair || {};

  const base = cid => '/build/' + encodeURIComponent(cid) + '/course';
  const n1 = (n, one, many) => n + ' ' + (n === 1 ? one : (many || one + 's'));
  const draftHref = (cid, id) => '#/c/' + encodeURIComponent(cid) + '/build/draft/' + encodeURIComponent(id);

  function pieceHtml(cid, p) {
    const lines = [];
    if (p.error) lines.push(`<div><b>Not fixed:</b> ${esc(p.error)}</div>`);
    if ((p.fixed || []).length) lines.push(`<div><b>Fixed:</b> ${esc(p.fixed.join('; '))}.</div>`);
    if ((p.claude_fixed || []).length) {
      lines.push(`<div><b>Claude fixed, without changing a word:</b> ${esc(p.claude_fixed.join('; '))}.</div>`);
    }
    if (p.thrown_away) lines.push(`<div><b>Not kept:</b> ${esc(p.thrown_away)}</div>`);
    if ((p.todo || []).length) {
      lines.push(`<div><b>Still to do:</b> ${esc(p.todo.map(t => t.what).join('; '))}. Open it to finish.</div>`);
    }
    if (!p.error && !lines.length) lines.push('<div>Nothing could be fixed without changing its words. Open it to finish.</div>');
    const where = p.passes ? 'passes every check now' : 'still needs a fix';
    return `<li class="brPiece">
      <a href="${draftHref(cid, p.draft_id)}" aria-label="Open ${esc(p.title)}">${esc(p.title)}</a>
      <span class="brState">${p.passes ? '✓ ' : ''}${esc(where)}</span>
      ${lines.join('')}</li>`;
  }

  Studio.buildout.writeExtras.push((cid, st, el, tools) => {
    const key = String(cid);
    const need = (st.items || []).filter(it => it.state === 'to_fix' && it.draft_id);
    const last = S.buildoutRepair[key] || null;
    if (!need.length && !last) { el.innerHTML = ''; return; }
    const edited = need.filter(it => it.edited).length;
    el.innerHTML = `<section class="boPanel brPanel" aria-labelledby="brH">
        <h3 id="brH" class="gwH" tabindex="-1">Pieces that need a fix</h3>
        ${need.length ? `<p>${esc(n1(need.length, 'piece'))} ${need.length === 1 ? 'does' : 'do'} not pass the
          checks yet. <b>Fix them</b> fixes what can be fixed without changing a single word a reader sees, one
          piece after another.${edited ? ` ${esc(n1(edited, 'piece'))} ${edited === 1 ? 'was' : 'were'} changed by
          hand, so ${edited === 1 ? 'it gets' : 'they get'} only the fixes that need no Claude.` : ''}
          You can stop it, and what is fixed stays fixed. Nothing is sent to Canvas.</p>
        <ul class="brNeed">${need.map(it => `<li><a href="${draftHref(cid, it.draft_id)}">${esc(it.title)}</a>${
          it.edited ? ' <span class="boBy">changed by you</span>' : ''}</li>`).join('')}</ul>
        <div class="bdActs">
          <button class="btn ai" type="button" id="brGo">Fix them</button>
        </div>` : '<p>Every piece passes the checks now.</p>'}
        ${last ? `<div class="brResult" role="status">
          <p><b>Last time:</b> ${esc(last.said || '')}</p>
          ${(last.pieces || []).length ? `<ul class="brPieces">${last.pieces.map(p => pieceHtml(cid, p)).join('')}</ul>` : ''}
          <button class="btn sm" type="button" id="brHide">Hide this report</button>
        </div>` : ''}
      </section>`;
    const go = el.querySelector('#brGo');
    if (go) {
      go.onclick = () => {
        go.disabled = true;
        runJob('Fixing ' + n1(need.length, 'piece'),
          () => api(base(cid) + '/repair', { body: { keys: need.map(it => it.key) } }),
          res => {
            S.buildoutRepair[key] = res || {};
            const said = (res && res.said) || 'Done. Nothing was sent to Canvas.';
            setStatus(said, 'ok');
            announce(said);
            S.buildout.focusStep = false;
            tools.repaint(res && res.state).then(() => {
              const h = document.getElementById('brH');
              if (h) h.focus();
            });
          }, { autoClose: true });
      };
    }
    const hide = el.querySelector('#brHide');
    if (hide) {
      hide.onclick = () => {
        delete S.buildoutRepair[key];
        tools.repaint(st);
      };
    }
  });
})();
