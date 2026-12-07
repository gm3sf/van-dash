/* Shared map looks for Macan Dash: the four styles and how Light grey / Slate blue are coloured.
   Used by the full map page (drive.html) and by the round map in the 911's dial. */
(function (W) {
const ESRI = "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}";
const DEM = "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png";
const SAT = {version:8, glyphs:"https://tiles.openfreemap.org/fonts/{fontstack}/{range}.pbf",
  sources:{sat:{type:"raster",tiles:[ESRI],tileSize:256,maxzoom:19,attribution:"Imagery © Esri, Maxar, Earthstar Geographics"},
    dem:{type:"raster-dem",tiles:[DEM],tileSize:256,encoding:"terrarium",maxzoom:14,attribution:"Terrain: Mapzen / AWS"},
    om:{type:"vector",url:"https://tiles.openfreemap.org/planet",attribution:"© OpenStreetMap"}},
  layers:[{id:"sat",type:"raster",source:"sat",paint:{"raster-saturation":-0.15,"raster-contrast":0.08}},
    {id:"hill",type:"hillshade",source:"dem",paint:{"hillshade-exaggeration":0.35,"hillshade-shadow-color":"#000","hillshade-highlight-color":"#fff"}},
    {id:"satRd",type:"line",source:"om","source-layer":"transportation",minzoom:13,filter:["!in","class","rail","transit","ferry"],paint:{"line-color":"#ffffff","line-opacity":["interpolate",["linear"],["zoom"],13,0.12,17,0.3],"line-width":["interpolate",["linear"],["zoom"],13,0.6,18,2.5]}},
    {id:"satRdN",type:"symbol",source:"om","source-layer":"transportation_name",minzoom:12,layout:{"symbol-placement":"line","text-field":["coalesce",["get","name:en"],["get","name"]],"text-font":["Noto Sans Bold"],"text-size":["interpolate",["linear"],["zoom"],12,10,17,14],"text-letter-spacing":0.06,"text-max-angle":35},paint:{"text-color":["match",["get","class"],["path","track"],"#ffe7a8","#ffffff"],"text-halo-color":"rgba(0,0,0,.85)","text-halo-width":1.6}},
    {id:"satWater",type:"symbol",source:"om","source-layer":"water_name",layout:{"text-field":["coalesce",["get","name:en"],["get","name"]],"text-font":["Noto Sans Italic"],"text-size":12},paint:{"text-color":"#cfe6ff","text-halo-color":"rgba(0,0,0,.8)","text-halo-width":1.4}},
    {id:"satPark",type:"symbol",source:"om","source-layer":"park",minzoom:9,layout:{"text-field":["coalesce",["get","name:en"],["get","name"]],"text-font":["Noto Sans Bold"],"text-size":12,"text-transform":"uppercase","text-letter-spacing":0.1},paint:{"text-color":"#d9f2c9","text-halo-color":"rgba(0,0,0,.85)","text-halo-width":1.5}},
    {id:"satPlace",type:"symbol",source:"om","source-layer":"place",filter:["in","class","city","town","village","hamlet","suburb","neighbourhood"],layout:{"text-field":["coalesce",["get","name:en"],["get","name"]],"text-font":["Noto Sans Bold"],"text-size":["match",["get","class"],"city",16,"town",14,12],"text-transform":"uppercase","text-letter-spacing":0.12},paint:{"text-color":"#ffffff","text-halo-color":"rgba(0,0,0,.85)","text-halo-width":1.8}}]};
const S = {
  pd:{t:"Light grey",style:"https://tiles.openfreemap.org/styles/liberty",ac:"#d5001c",pitch:50,
      land:"#f0efeb",res:"#e6e4df",park:"#cfe6bd",grass:"#d9ecc9",wood:"#b5d8a0",water:"#a3caea",bld:"#d6d2ca",bld3:"#dcd8cf",
      road:"#ffffff",out:"#a9aeb5",major:"#f7cf8f",majOut:"#d6ad6a",label:"#25282d",halo:"#ffffff",ow:0.75,mw:0.9},
  md:{t:"Slate blue",style:"https://tiles.openfreemap.org/styles/liberty",ac:"#e2001a",pitch:50,
      land:"#34445a",res:"#3a4b62",park:"#557a5c",grass:"#5b8062",wood:"#4d7253",water:"#6c9fcf",bld:"#4a5c74",bld3:"#5b6d86",
      road:"#ffffff",out:"#0d1218",major:"#f2a93b",majOut:"#0d1218",label:"#ffffff",halo:"#18212c",ow:1.1,mw:1.4},
  lib:{t:"3D view",style:"https://tiles.openfreemap.org/styles/liberty",ac:"#d5001c",pitch:60,soft:true},
  sat:{t:"Satellite · terrain",style:SAT,ac:"#d5001c",pitch:65,terrain:true}
};
function tint(map, k){
  const s = S[k];
  if (s.soft) { for (const l of map.getStyle().layers) { if (l.type !== "line" || !/motorway|trunk|primary/.test(l.id) || /label|shield/.test(l.id)) continue; try { map.setPaintProperty(l.id, "line-color", /casing/.test(l.id) ? "#d6ad6a" : "#f7cf8f"); } catch (e) {} } return; }
  if (!s.road) return;
  const set = (id, p, v) => { try { map.setPaintProperty(id, p, v); } catch (e) {} };
  const ROAD = /road|highway|street|bridge|tunnel/, SKIP = /rail|path|pier|area|track|ferry|aeroway|label|shield|oneway|transit|cable/;
  const MAJ = /motorway|trunk|primary/;
  for (const l of map.getStyle().layers) {
    const id = l.id, t = l.type;
    if (/_ol$/.test(id)) { set(id, "line-color", MAJ.test(id) ? s.majOut : s.out); continue; }
    if (t === "background") set(id, "background-color", s.land);
    else if (t === "raster") set(id, "raster-opacity", 0.25);
    else if (t === "fill") {
      if (/water|ocean|lake/.test(id)) set(id, "fill-color", s.water);
      else if (/wood|forest/.test(id)) set(id, "fill-color", s.wood);
      else if (/grass|meadow|wetland|farm|scrub/.test(id)) set(id, "fill-color", s.grass);
      else if (/park|garden|golf|pitch|cemetery|landcover/.test(id)) set(id, "fill-color", s.park);
      else if (/building/.test(id)) set(id, "fill-color", s.bld);
      else if (/residential|landuse|hospital|school|commercial|industrial/.test(id)) set(id, "fill-color", s.res);
      set(id, "fill-opacity", 1); try { map.setPaintProperty(id, "fill-pattern", undefined); } catch (e) {}
    }
    else if (t === "fill-extrusion") set(id, "fill-extrusion-color", s.bld3);
    else if (t === "line") {
      if (/water|river|stream|canal/.test(id)) set(id, "line-color", s.water);
      else if (/park.*outline|boundary|admin/.test(id)) {}
      else if (ROAD.test(id) && !SKIP.test(id)) {
        if (/casing/.test(id)) { set(id, "line-opacity", 0); continue; }
        const maj = MAJ.test(id), w = l.paint && l.paint["line-width"];
        set(id, "line-color", maj ? s.major : s.road); set(id, "line-opacity", 1);
        if (w != null && !map.getLayer(id + "_ol")) {
          const o = { id: id + "_ol", type: "line", source: l.source, paint: { "line-color": maj ? s.majOut : s.out, "line-width": maj ? s.mw : s.ow, "line-gap-width": w } };
          if (l["source-layer"]) o["source-layer"] = l["source-layer"];
          if (l.filter) o.filter = l.filter; if (l.minzoom != null) o.minzoom = l.minzoom; if (l.maxzoom != null) o.maxzoom = l.maxzoom;
          o.layout = { "line-cap": "butt", "line-join": "round" };
          try { map.addLayer(o, id); } catch (e) {}
        }
      }
    }
    else if (t === "symbol") { set(id, "text-color", s.label); set(id, "text-halo-color", s.halo); set(id, "text-halo-width", 1.5); }
    if (t === "symbol" && l.layout && l.layout["text-field"]) { try { map.setLayoutProperty(id, "text-transform", "uppercase"); map.setLayoutProperty(id, "text-letter-spacing", 0.12); } catch (e) {} }
  }
}
/* satellite terrain and 3D buildings, after a style loads */
function extras(map, k) {
  if (S[k].terrain) { try { map.setTerrain({source:"dem",exaggeration:1.4}); } catch (e) {} }
  if (k === "lib") {
    const has = map.getStyle().layers.some(l => l.type === "fill-extrusion");
    if (!has && map.getSource("openmaptiles")) try { map.addLayer({id:"b3d",type:"fill-extrusion",source:"openmaptiles","source-layer":"building",minzoom:14,paint:{"fill-extrusion-color":"#c9c4bb","fill-extrusion-height":["coalesce",["get","render_height"],8],"fill-extrusion-base":["coalesce",["get","render_min_height"],0],"fill-extrusion-opacity":0.9}}); } catch (e) {}
  }
}
W.MDS = { S: S, tint: tint, extras: extras };
})(window);
