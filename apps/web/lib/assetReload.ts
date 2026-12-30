// A page opened while a deploy goes out can come from the new version and one of its scripts from
// the old one, which answers 404 (K-1081, decision 0939; seen in production 2026-12-26). React then
// replaced the whole page with "Application error". The new version is everywhere seconds later, so
// this <head> script loads the page again: at most three times for one address, each after a longer
// wait. It acts only before the page has hydrated, when the reader cannot have typed anything into
// it, and never when they are leaving or have no connection.

export const ASSET_RELOAD_KEY = "k-asset-reload";
/** The wait before each reload; its length is the most reloads. */
export const ASSET_RELOAD_WAITS = [400, 2_000, 5_000];
/** Reloads older than this belong to another deploy. */
export const ASSET_RELOAD_MS = 60_000;

const ASSET_RELOAD_FN = `function(W,D,KEY,WAITS,TTL){
var S;try{S=W.sessionStorage;S.getItem(KEY)}catch(e){return}
var timer=0,leaving=false,here=W.location.pathname+W.location.search;
W.addEventListener("pagehide",function(){leaving=true;W.clearTimeout(timer)});
W.addEventListener("error",function(e){
var t=e.target,src=t&&(t.tagName==="SCRIPT"?t.src:t.tagName==="LINK"&&t.rel==="stylesheet"?t.href:"");
if(!src||src.indexOf(W.location.origin+"/_next/static/")!==0)return;
if(timer||leaving||W.navigator.onLine===false||D.documentElement.hasAttribute("data-hydrated"))return;
var r=null;try{r=JSON.parse(S.getItem(KEY)||"null")}catch(x){}
var n=r&&r.at===here&&Date.now()-r.t<TTL?r.n:0;
if(n>=WAITS.length)return;
timer=W.setTimeout(function(){
if(leaving)return;
try{S.setItem(KEY,JSON.stringify({at:here,n:n+1,t:Date.now()}))}catch(x){return}
W.location.reload();
},WAITS[n]);
},true);
}`;

/** The <head> script. */
export const ASSET_RELOAD_SCRIPT = `(${ASSET_RELOAD_FN})(window,document,${JSON.stringify(ASSET_RELOAD_KEY)},${JSON.stringify(ASSET_RELOAD_WAITS)},${ASSET_RELOAD_MS});`;
