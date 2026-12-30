// The height of each section a page loads after mount, held when the reader comes back to the page
// in a full load (K-1029, decision 0900). Back to a page that was left by a full load (an organization
// page opened in full, a record off the site) loads the page anew, without the tab's memory
// (lib/tabMemory.ts), so those sections start empty and the browser clamps the scroll position to the
// shorter page. The sections note their drawn height here, per address and window width, in
// sessionStorage (this tab only; numbers, never content). HELD_SCRIPT runs in <head> on a Back or
// Forward load only: it gives each noted section its old height before the body is parsed, so the
// first frame is as tall as the page the reader left and the browser restores the place exactly.
// Each section lets go of its height when its own rows are drawn, at the same height.
export const HELD_KEY = "k-held";
export const HELD_ATTR = "data-held";
/** The style element HELD_SCRIPT adds. */
export const HELD_STYLE_ID = "k-held";
/** Addresses kept. */
export const HELD_MAX_PAGES = 30;

/** Per address: the window width, and each section's height. */
export type HeldStore = Record<string, { w: number; b: Record<string, number> }>;

/** The script's function, as source text (ES2017, no dependencies), called with the window, the document and the key. */
export const HELD_FN = `function(W,D,KEY){
try{
var nav=W.performance&&W.performance.getEntriesByType?W.performance.getEntriesByType("navigation")[0]:null;
if(!nav||nav.type!=="back_forward")return;
var all=JSON.parse(W.sessionStorage.getItem(KEY)||"{}");
var e=all[W.location.pathname+W.location.search];
if(!e||e.w!==W.innerWidth||!e.b)return;
var css="";
for(var k in e.b){var h=Math.round(Number(e.b[k])*1e6)/1e6;
if(/^[a-z0-9-]+$/.test(k)&&h>0&&h<100000)css+='[data-held="'+k+'"]{min-height:'+h+'px;box-sizing:border-box}';}
if(!css)return;
var s=D.createElement("style");s.id="${HELD_STYLE_ID}";s.textContent=css;D.head.appendChild(s);
}catch(x){}
}`;

export const HELD_SCRIPT = `(${HELD_FN})(window,document,${JSON.stringify(HELD_KEY)});`;

// The sections' side is lib/useHeld.ts.
