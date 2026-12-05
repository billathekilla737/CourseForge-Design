/* officeview.js: page through a Word document or a PowerPoint deck inside
   the app, so checking a file never means opening another program.

   Everything is drawn here, from the copy on this computer: the viewer is
   given no font source (fonts: []), so it never reaches Google Fonts or
   anywhere else, and hyperlinks inside the file are drawn but not followed.
   The rendering is close to Office's, not identical: unusual fonts, SmartArt
   and animation can look different. It is for reading content and checking
   alt text, not for proofing a design. */
import { DocxScrollViewer } from '../vendor/ooxml/dist/docx.mjs';
import { PptxScrollViewer } from '../vendor/ooxml/dist/pptx.mjs';

const live = new Map();     // host element -> viewer

const COMMON = {
  fonts: [],
  gap: 16,
  paddingTop: 16,
  paddingBottom: 16,
  enableTextSelection: true,
  enableHyperlinks: false,
  pageShadow: '0 1px 3px rgba(0,0,0,.18), 0 0 0 1px rgba(0,0,0,.12)',
};

function dispose(host) {
  const v = live.get(host);
  if (!v) return;
  live.delete(host);
  try { v.destroy(); } catch (_) { /* already gone */ }
}

/* The bytes, fetched with the page's key so a refusal comes back as the
   server's own sentence rather than as a viewer that silently stays blank. */
async function bytesOf(url) {
  const headers = {};
  const key = typeof window.studioKey === 'function' ? window.studioKey() : '';
  if (key) headers['X-Studio-Key'] = key;
  const res = await fetch(url, { headers, cache: 'no-store' });
  if (!res.ok) {
    let why = 'HTTP ' + res.status;
    try { why = (await res.json()).error || why; } catch (_) { /* not JSON */ }
    throw new Error(why);
  }
  return res.arrayBuffer();
}

/* kind is 'pptx' or 'docx'. Resolves with the number of slides or pages. */
async function mount(host, url, kind) {
  dispose(host);
  host.replaceChildren();
  host.setAttribute('aria-busy', 'true');
  const Viewer = kind === 'pptx' ? PptxScrollViewer : DocxScrollViewer;
  const viewer = new Viewer(host, { ...COMMON, background: 'transparent' });
  live.set(host, viewer);
  try {
    await viewer.load(await bytesOf(url));
  } catch (err) {
    if (live.get(host) === viewer) dispose(host);
    host.setAttribute('aria-busy', 'false');
    throw err;
  }
  host.setAttribute('aria-busy', 'false');
  if (live.get(host) !== viewer) return 0;        // replaced while it loaded
  return kind === 'pptx' ? viewer.slideCount : viewer.pageCount;
}

function relayout(host) {
  const v = live.get(host);
  if (v && typeof v.relayout === 'function') v.relayout();
}

window.OfficeView = { mount, dispose, relayout };
