// A view switch keeps the reader's place even when it ends in a full page load (K-644, decision
// 0656). A segmented choice, a pager, or a menu that submits on change loads the same page with a
// new address and keeps the scroll position (design spec section 2). Next.js does that on a
// client-side navigation, but it falls back to a full page load when the client cannot use the
// server's answer, which happens to any tab opened before a deploy: the new build's page data does
// not match the old build in the tab. A full load starts at the top of the page, so after every
// deploy the reader's next click jumped to the top.
//
// The full load is a reload of the page the reader was on, not the address they chose (seen in
// production on 2026-12-07), so the click is lost as well as the place.
//
// KEEP_SCROLL_SCRIPT runs in <head>, before the body is parsed and before React hydrates:
//
// - A plain click on a link marked data-keep-scroll, or the submit of a GET form marked
//   data-keep-scroll, to an address on this site records where it was made, the address it goes
//   to, and the scroll position in sessionStorage (this tab only). The path does not matter: some
//   view switches open a sibling page (the district map's Chamber switch goes from
//   /dashboards/districts/tx-lower to tx-upper), and the mark alone says the control switches the
//   view in place (K-646, decision 0656). Only such controls carry the mark.
// - When the client-side navigation reaches the address (history.pushState or replaceState to it),
//   the record is dropped: nothing more to do.
// - Otherwise the next page load in the tab reads and removes the record, within a few seconds of
//   the click. A load of the chosen address scrolls back to the recorded position once the page is
//   parsed, and again once it has loaded (images and fonts can move it), unless the reader has
//   scrolled, tapped, or pressed a key since. A load of the page the click was made on (the click
//   was lost to a full reload) goes on to the chosen address at once, before the page is drawn,
//   keeping the record for that load.
// - A view switch that is neither a link nor a form (the map's Bill type menu, which calls the
//   router) records its address itself through window.__kKeepScroll(href), just before it navigates.

/** The sessionStorage key of the record. */
export const KEEP_SCROLL_KEY = "k-keep-scroll";
/** How long after the click a page load may still use the record. */
export const KEEP_SCROLL_MS = 20000;
/** The attribute a link or GET form carries to keep the scroll position across a full load. */
export const KEEP_SCROLL_ATTR = "data-keep-scroll";

/**
 * The script's function, as source text (ES2017, no dependencies), called with the window, the
 * document, the storage key, and the time limit. Written as text, not compiled code, so what the
 * browser runs is exactly what the test runs.
 */
export const KEEP_SCROLL_FN = `function(W,D,KEY,TTL){
var S;try{S=W.sessionStorage}catch(e){return}
if(!S)return;
var ATTR="${KEEP_SCROLL_ATTR}";
var rec=null;
try{rec=JSON.parse(S.getItem(KEY)||"null");S.removeItem(KEY)}catch(e){rec=null}
var nav=W.performance&&W.performance.getEntriesByType?W.performance.getEntriesByType("navigation")[0]:null;
var type=nav?nav.type:"navigate";
var age=rec?Date.now()-rec.at:Infinity;
var here=W.location.pathname+W.location.search;
var fresh=rec&&typeof rec.y==="number"&&typeof rec.to==="string"&&age>=0&&age<TTL&&(type==="navigate"||type==="reload");
if(fresh&&rec.to!==here&&rec.from===here){
try{S.setItem(KEY,JSON.stringify(rec))}catch(e){return}
W.location.replace(rec.to);
return;
}
if(fresh&&rec.to===here){
var y=rec.y,moved=false;
var stop=function(){moved=true};
["wheel","touchstart","keydown","mousedown"].forEach(function(n){W.addEventListener(n,stop,{once:true,passive:true})});
var put=function(){if(!moved&&Math.abs(W.scrollY-y)>1)W.scrollTo(0,y)};
D.addEventListener("DOMContentLoaded",put);
W.addEventListener("load",function(){put();W.setTimeout(put,250)});
}
function save(u){
if(u.origin!==W.location.origin)return;
try{S.setItem(KEY,JSON.stringify({from:W.location.pathname+W.location.search,to:u.pathname+u.search,y:W.scrollY,at:Date.now()}))}catch(e){}
}
W.__kKeepScroll=function(h){try{save(new W.URL(String(h),W.location.href))}catch(e){}};
var H=W.history;
["pushState","replaceState"].forEach(function(m){
var o=H&&H[m];
if(typeof o!=="function")return;
H[m]=function(st,t,url){
var r=o.apply(H,arguments);
try{if(url!=null){var x=new W.URL(String(url),W.location.href);var c=JSON.parse(S.getItem(KEY)||"null");
if(c&&c.to===x.pathname+x.search)S.removeItem(KEY)}}catch(e){}
return r;
};
});
D.addEventListener("click",function(e){
if(e.button!==0||e.metaKey||e.ctrlKey||e.shiftKey||e.altKey)return;
var t=e.target,a=t&&t.closest?t.closest("a[href]"):null;
if(!a||!a.hasAttribute(ATTR)||a.hasAttribute("download"))return;
if(a.target&&a.target!=="_self")return;
save(new W.URL(a.getAttribute("href"),W.location.href));
},true);
D.addEventListener("submit",function(e){
var f=e.target;
if(!f||f.tagName!=="FORM"||!f.hasAttribute(ATTR))return;
if((f.getAttribute("method")||"get").toLowerCase()!=="get")return;
if(f.target&&f.target!=="_self")return;
var u=new W.URL(f.getAttribute("action")||W.location.href,W.location.href);
var p=new W.URLSearchParams(),fd=new W.FormData(f,e.submitter||undefined);
fd.forEach(function(v,k){if(typeof v==="string")p.append(k,v)});
u.search=p.toString();
save(u);
},true);
}`;

/** Records a view switch made through the router, as a marked click would (the <head> script's
 * hook; nothing happens where the script has not run). */
export function keepScrollTo(href: string): void {
  (window as Window & { __kKeepScroll?: (href: string) => void }).__kKeepScroll?.(href);
}

/** The <head> script. */
export const KEEP_SCROLL_SCRIPT = `(${KEEP_SCROLL_FN})(window,document,${JSON.stringify(KEEP_SCROLL_KEY)},${KEEP_SCROLL_MS});`;
