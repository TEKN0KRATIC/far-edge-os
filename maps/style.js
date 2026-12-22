/* The map style for every stored area, shared by the map page and Manage > Map areas.

   Each stored area is its own source. The least detailed area (normally the world map) is
   drawn everywhere. An area with more detail is drawn over it once the map is zoomed in past
   the least detailed one, so the same places are not labelled twice at small scales; its land
   and water cover what is beneath. Areas with the same detail are drawn side by side at every
   zoom. Needs basemaps.js loaded first. */
/* What the map page can switch on and off. Each entry says which of the style's layers belong to it, by the
   part of the map data they draw ("source-layer") and whether they are writing (symbols) or shapes. Switching
   roads off takes their names with them, so that no road number is left on an empty map. */
var FAR_EDGE_LAYERS = [
  {id: 'pois', name: 'Shops, services and landmarks', has: function (l) { return l['source-layer'] === 'pois'; }},
  {id: 'places', name: 'Town and country names', has: function (l) { return l['source-layer'] === 'places'; }},
  {id: 'roads', name: 'Roads, railways and paths', has: function (l) { return l['source-layer'] === 'roads'; }},
  {id: 'roadnames', name: 'Road names and numbers', has: function (l) { return l['source-layer'] === 'roads' && l.type === 'symbol'; }},
  {id: 'buildings', name: 'Buildings', has: function (l) { return l['source-layer'] === 'buildings'; }},
  {id: 'land', name: 'Parks, woods and other land use', has: function (l) { return l['source-layer'] === 'landuse' || l['source-layer'] === 'landcover'; }},
  {id: 'borders', name: 'Borders', has: function (l) { return l['source-layer'] === 'boundaries'; }}
];

/* off: ids from FAR_EDGE_LAYERS that are not to be shown (none if left out). */
function farEdgeMapStyle(areas, dark, off) {
  function hidden(l) { return (off || []).some(function (id) { return FAR_EDGE_LAYERS.some(function (g) { return g.id === id && g.has(l); }); }); }
  var origin = location.origin;
  var stored = areas.filter(function (a) { return a.stored; }).sort(function (a, b) { return a.zoom - b.zoom; });
  var flavor = basemaps.namedFlavor(dark ? 'dark' : 'light');
  var base = stored.length ? stored[0].zoom : 0, sources = {}, layers = [];
  stored.forEach(function (a, i) {
    var id = 'area-' + a.name;
    sources[id] = {type: 'vector', url: 'pmtiles://' + origin + '/maps/data/' + a.name + '.pmtiles' + (a.date ? '?v=' + a.date : ''),
                   attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors, Protomaps'};
    basemaps.layers(id, flavor, {lang: 'en'}).forEach(function (l) {
      if (i > 0 && l.type === 'background') return;
      var copy = Object.assign({}, l, {id: a.name + ':' + l.id});
      if (hidden(l)) copy.layout = Object.assign({}, l.layout, {visibility: 'none'});
      if (a.zoom > base) copy.minzoom = Math.max(l.minzoom || 0, base + 0.5);
      layers.push(copy);
    });
  });
  return {version: 8, glyphs: origin + '/maps/fonts/{fontstack}/{range}.pbf',
          sprite: origin + '/maps/sprites/v4/' + (dark ? 'dark' : 'light'), sources: sources, layers: layers};
}
