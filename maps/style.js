/* The map style for every stored area, shared by the map page and Manage > Map areas.

   Each stored area is its own source. The least detailed area (normally the world map) is
   drawn everywhere. An area with more detail is drawn over it once the map is zoomed in past
   the least detailed one, so the same places are not labelled twice at small scales; its land
   and water cover what is beneath. Areas with the same detail are drawn side by side at every
   zoom. Needs basemaps.js loaded first. */
function farEdgeMapStyle(areas, dark) {
  var origin = location.origin;
  var stored = areas.filter(function (a) { return a.stored; }).sort(function (a, b) { return a.zoom - b.zoom; });
  var flavor = basemaps.namedFlavor(dark ? 'dark' : 'light');
  var base = stored.length ? stored[0].zoom : 0, sources = {}, layers = [];
  stored.forEach(function (a, i) {
    var id = 'area-' + a.name;
    sources[id] = {type: 'vector', url: 'pmtiles://' + origin + '/maps/data/' + a.name + '.pmtiles',
                   attribution: '&copy; OpenStreetMap contributors, Protomaps'};
    basemaps.layers(id, flavor, {lang: 'en'}).forEach(function (l) {
      if (i > 0 && l.type === 'background') return;
      var copy = Object.assign({}, l, {id: a.name + ':' + l.id});
      if (a.zoom > base) copy.minzoom = Math.max(l.minzoom || 0, base + 0.5);
      layers.push(copy);
    });
  });
  return {version: 8, glyphs: origin + '/maps/fonts/{fontstack}/{range}.pbf',
          sprite: origin + '/maps/sprites/v4/' + (dark ? 'dark' : 'light'), sources: sources, layers: layers};
}
