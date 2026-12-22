/* Far Edge OS: sets up PDF.js's own viewer for this box. Loaded before it.
   A document is named as viewer.html?/files/data/book.pdf#page=3 : the address as it is, with nothing to escape. */
(function () {
  var asked = location.search.slice(1), from = document.referrer;
  if (asked.charAt(0) === '/') history.replaceState(history.state, '', location.pathname + '?file=' + encodeURIComponent(asked) + location.hash);
  /* Only this box's documents, named once. (PDF.js does not mind capitals in "file", and takes the last one.) */
  var named = [], where;
  new URLSearchParams(location.search).forEach(function (value, key) { if (key.toLowerCase() === 'file') named.push(value); });
  try { where = new URL(named[0], location.origin); } catch (e) { where = null; }
  if (named.length !== 1 || !where || where.origin !== location.origin || !/^\/(files\/data|content)\/./.test(where.pathname)) location.replace('/files/');
  /* The page someone came from keeps its place (a search, a conversation) in the part of its address that browsers do not pass on,
     so Files and Ask leave their whole address here when a document is opened. */
  try {
    var left = sessionStorage.getItem('faredge-from') || '';
    if (from && left.split('#')[0] === from.split('#')[0]) from = left;
  } catch (e) { /* private windows may not allow it */ }
  document.addEventListener('webviewerloaded', function () {
    var options = window.PDFViewerApplicationOptions;
    options.set('defaultUrl', '');
    options.set('enableScripting', false);          // programs inside a document are not run
    options.set('annotationEditorMode', -1);        // for reading: no drawing or signing tools
    options.set('disablePreferences', true);
    if (window.innerWidth < 840) options.set('sidebarViewOnLoad', 0);      // on a phone the contents would cover the page
    options.set('externalLinkTarget', 2);           // a web address in a document opens in a new tab
    options.set('externalLinkRel', 'noopener noreferrer nofollow');
  });
  document.addEventListener('DOMContentLoaded', function () {
    var open = document.getElementById('secondaryOpenFile'), bar = document.getElementById('toolbarViewerLeft');
    if (open) open.hidden = true;
    if (!bar) return;
    var back = document.createElement('a'), here = from && from.indexOf(location.origin + '/') === 0;
    back.id = 'faredgeBack'; back.href = here ? from : '/files/'; back.textContent = here ? '\u2190 Back' : 'Files';
    bar.insertBefore(back, bar.firstChild);
  });
})();
