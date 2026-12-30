// A toggle never reloads the page, even when it is used before the page's scripts have run (K-645,
// decision 0657), and never before the part of the page it sits in has hydrated (K-673, decision
// 0672). A toggle is a control that changes the view of the content under it: a segmented choice,
// a pager link, a menu that changes the view, or any link or GET form marked data-keep-scroll
// (K-644). Once React has hydrated a toggle, the router handles it in place. Before that, the
// server's markup is all there is: a toggle is a plain link or a plain form, and a click on it is a
// full page load that starts at the top. On a phone, with the map's scripts, that window lasts
// seconds.
//
// Hydration is not one moment. The root layout hydrates first, and its effects run, while a page's
// content waits in a Suspense boundary for its own code (a big page plus the MapLibre bundle). A
// guard that let go when the root hydrated let those clicks through as page loads (K-673, measured
// in production: scrollY 7570 to 0). So the guard asks each clicked element: React has hydrated a
// DOM element once it carries React's props (a `__reactProps$…` key).
//
// TOGGLE_GUARD_SCRIPT runs in <head>, before the body is parsed:
//
// - A plain click (button 0, no modifier key, no target other than _self, no download, same origin,
//   not just a #fragment) on a toggle link that React has not hydrated is stopped (no page load)
//   and remembered, the last one only (a later click's address was drawn without the earlier
//   choice, so replaying both would lose one). A toggle link is one marked data-toggle,
//   data-keep-scroll, or data-hold-nav, or one inside nav.seg, nav.pager, or [data-hold-nav]. The
//   link is marked aria-busy while it waits, and a segment is marked aria-current at once, so the
//   segmented control shows the choice before the page can act on it.
// - The submit of a marked GET form that React has not hydrated is held the same way.
// - The change of a native <select> marked data-toggle (MenuSelect before hydration) loads nothing
//   by itself, but the hydrated menu that replaces it would forget the choice, so the choice is
//   remembered for the menu to take (window.__kToggle.take).
// - ToggleGuard (components/ToggleGuard.tsx, root layout) calls window.__kToggle.hydrated(push)
//   once the root has hydrated, handing over the router. From then on, every few milliseconds the
//   guard looks at the held control: once React has hydrated it, the click (or submit) happens
//   again on the same element and its own handler takes it (Segmented with scroll={false},
//   PagerLink holding the pager). If the element has left the document, the address goes to the
//   router (push, which keeps the scroll position).
// - A safety net, last on the window: a plain click on a toggle link that reaches the window with
//   nothing having prevented it would be a page load. That happens when React has drawn an element
//   but not yet committed it, or when no handler takes the link. It is stopped and held like the
//   rest; after a few such misses the address goes to the router instead.
// - A replay is confirmed (K-675, decision 0673; K-676, decision 0674). next/link can take the
//   replayed click (preventDefault) while Next's router is still starting up and then never
//   navigate: the click was lost, seen in production. So after a replay, or a push, the guard keeps
//   watching until the address (path and query) is the held one. Only that confirms it. An RSC
//   request for the address is not proof: Next's action queue discards a pending navigation when
//   another navigate or restore action is dispatched while it waits, so a navigation sent during
//   startup can fetch its page (200) and still never commit (K-676, measured in production). The
//   script wraps window.fetch before Next loads and notes every request that carries the _rsc
//   parameter or the RSC: 1 header (prefetches aside), by path and query without _rsc: when it
//   began, when its response arrived (the fetch promise resolved; the body is left alone), and when
//   it settled (resolved or failed). While the address has not arrived, the guard sends the address
//   again through the router's push when no RSC request for it began within TOGGLE_RETRY_MS of the
//   last send, or when one that began after the last send settled TOGGLE_STALL_MS ago. While such a
//   request is in flight it waits, so a slow server never causes a second send. One click is sent
//   at most TOGGLE_SENDS times. If the address changes to a third one (a redirect, or the reader
//   went elsewhere), the guard lets go.
// - The place is held. From the replay until TOGGLE_HOLD_MS after the address arrives, retries
//   included, if the window moves and the reader has not (no wheel, touchmove, keydown, or
//   pointerdown since the click), the guard scrolls it back to where it was at the click, at once.
//   A page now too short for that gets the room it lacks under the footer (--pager-hold, as
//   lib/pagerHold.ts adds it), given back as the reader scrolls up. A pager link is left to the
//   pager's own hold (K-474), which moves the window on purpose to keep the pager's row under the
//   pointer.
// - If the address has not arrived TOGGLE_GUARD_MS after the click (the page's scripts failed to
//   load, or the router never took it), and no RSC request for it is in flight, the guard turns off
//   and the click goes ahead as a plain page load (location.assign, or the form's submit), so a
//   control never stays dead. While a request is in flight the guard waits for it first. The K-644
//   script keeps the place across the load. Once the address has arrived, this never happens.
//
// With scripts off the script never runs, and every toggle is the plain link or form it always was
// (decision 0067).

/** The attribute every shared toggle carries (Segmented, PagerLink, MenuSelect, BillTypeMenu). */
export const TOGGLE_ATTR = "data-toggle";
/** The attribute a hand-made view switch, or a container of them, carries for the guard. */
export const HOLD_NAV_ATTR = "data-hold-nav";
/** A link this matches, or sits in, is a view switch: it changes only the view of the page. */
export const VIEW_SWITCH_SELECTOR = `[${TOGGLE_ATTR}],[data-keep-scroll],[${HOLD_NAV_ATTR}],nav.seg,nav.pager`;
/** The attribute the root element gets once React has hydrated the root layout. */
export const HYDRATED_ATTR = "data-hydrated";
/** How long a remembered click waits to be taken before it goes ahead as a page load. */
export const TOGGLE_GUARD_MS = 10000;
/** How often the guard looks at a held control. */
export const TOGGLE_POLL_MS = 30;
/** How many replays may miss the router before the address goes to the router directly. */
export const TOGGLE_MISSES = 3;
/** How long after a replay or a push, with no RSC request for the address begun, the router is asked again. */
export const TOGGLE_RETRY_MS = 400;
/** How long after an RSC response for the held address, with the address still not there, the
 * router is asked again: Next can drop a navigation whose response has arrived (K-676). */
export const TOGGLE_STALL_MS = 1500;
/** How many times, at most, one held click is sent (the replay or first push, and the retries). */
export const TOGGLE_SENDS = 6;
/** How long after the address arrives the guard still holds the scroll position. */
export const TOGGLE_HOLD_MS = 1500;

/** What the script puts on window for ToggleGuard and MenuSelect. */
export type ToggleGuardApi = {
  /** The root has hydrated: start replaying, and use this to navigate when a held element is gone. */
  hydrated: (push?: (href: string) => void) => void;
  /** The value chosen on this native select before hydration, once, or null. */
  take: (el: Element | null) => string | null;
};

/**
 * The script's function, as source text (ES2017, no dependencies), called with the window, the
 * document, and the time limit. Written as text, not compiled code, so what the browser runs is
 * exactly what the test runs.
 */
export const TOGGLE_GUARD_FN = `function(W,D,TTL){
var R=D.documentElement,T="${TOGGLE_ATTR}",K="data-keep-scroll",N="${HOLD_NAV_ATTR}",H="${HYDRATED_ATTR}";
var IN="nav.seg,nav.pager,["+N+"]",POLL=${TOGGLE_POLL_MS},MISSES=${TOGGLE_MISSES},RETRY=${TOGGLE_RETRY_MS},HOLD=${TOGGLE_HOLD_MS};
var STALL=${TOGGLE_STALL_MS},SENDS=${TOGGLE_SENDS};
var ROOM="--pager-hold";
var off=false,pend=null,timer=0,poll=0,picks=[],push=null,replaying=null;
var watch=null,rsc={},inputs=0,mine=false;
function now(){var P=W.performance;return P&&typeof P.now==="function"?P.now():Date.now()}
function ready(el){try{var k=Object.keys(el);for(var i=0;i<k.length;i++)if(k[i].indexOf("__reactProps")===0)return true}catch(e){}return false}
function marked(el){return !!el&&(el.hasAttribute(T)||el.hasAttribute(K)||el.hasAttribute(N))}
function busy(el,on){try{if(on)el.setAttribute("aria-busy","true");else el.removeAttribute("aria-busy")}catch(e){}}
function key(h){try{var u=new W.URL(String(h),W.location.href);u.hash="";u.searchParams.delete("_rsc");u.searchParams.sort();return u.pathname+u.search}catch(e){return null}}
function here(){return key(W.location.href)}
function hdr(h,n){
if(!h)return null;
try{
if(typeof h.get==="function")return h.get(n);
if(Array.isArray(h)){for(var i=0;i<h.length;i++)if(String(h[i][0]).toLowerCase()===n)return String(h[i][1]);return null}
for(var k in h)if(k.toLowerCase()===n)return String(h[k]);
}catch(e){}
return null;
}
function note(input,init){
var url=typeof input==="string"?input:input&&(input.url||input.href)||String(input);
var h=init&&init.headers?init.headers:input&&typeof input==="object"?input.headers:null;
var u=new W.URL(url,W.location.href);
if(u.origin!==W.location.origin)return;
if(!u.searchParams.has("_rsc")&&hdr(h,"rsc")!=="1")return;
if(hdr(h,"next-router-prefetch")||hdr(h,"next-router-segment-prefetch"))return;
var k=key(u.href);if(!k)return null;
var q={b:now(),r:0,s:0},a=rsc[k]||(rsc[k]=[]);
a.push(q);if(a.length>8)a.shift();
return q;
}
function reqs(k,since){
var a=rsc[k]||[],o={fly:false,s:0};
for(var i=0;i<a.length;i++){var q=a[i];if(q.b<since)continue;if(!q.s)o.fly=true;else if(q.s>o.s)o.s=q.s}
return o;
}
var F=W.fetch;
if(typeof F==="function")W.fetch=function(input,init){
var q=null;try{q=note(input,init)}catch(e){}
var res=F.apply(W,arguments);
if(q){try{res.then(function(){q.r=q.s=now()},function(){q.s=now()})}catch(e){q.s=now()}}
return res;
};
function scrollY(){return W.scrollY||0}
function room(){try{return parseFloat(R.style.getPropertyValue(ROOM))||0}catch(e){return 0}}
function setRoom(px){try{if(px>0)R.style.setProperty(ROOM,px+"px");else R.style.removeProperty(ROOM)}catch(e){}}
function ownHeight(){var s=D.scrollingElement||R;return (s&&s.scrollHeight||0)-room()}
function toggleLink(e){
if(e.button!==0||e.metaKey||e.ctrlKey||e.shiftKey||e.altKey)return null;
var t=e.target,a=t&&t.closest?t.closest("a[href]"):null;
if(!a||a.hasAttribute("download"))return null;
if(a.target&&a.target!=="_self")return null;
if(!marked(a)&&!a.closest(IN))return null;
var u;try{u=new W.URL(a.getAttribute("href"),W.location.href)}catch(x){return null}
if(u.origin!==W.location.origin)return null;
var h=new W.URL(W.location.href);
if(u.hash&&u.pathname===h.pathname&&u.search===h.search)return null;
return {el:a,href:u.pathname+u.search+u.hash};
}
function pick(a){
try{var nav=a.closest("nav.seg");if(!nav)return;
var c=nav.querySelectorAll("a[aria-current]");for(var i=0;i<c.length;i++)if(c[i]!==a)c[i].removeAttribute("aria-current");
a.setAttribute("aria-current","page")}catch(e){}
}
function hold(p,fresh){
if(fresh)drop();
if(pend&&pend.el!==p.el)busy(pend.el,false);
if(p.y==null){p.y=scrollY();p.inputs=inputs}
pend=p;busy(p.el,true);
if(fresh||!timer){W.clearTimeout(timer);timer=W.setTimeout(expire,TTL)}
if(!poll)poll=W.setTimeout(tick,POLL);
}
function settle(){W.clearTimeout(timer);timer=0}
function drop(){if(watch){watch=null;if(!pend)settle()}}
function follow(p){
var k=p.href?key(p.href):null;
if(!k){watch=null;return}
var t=now();
watch={p:p,key:k,from:here(),t0:t,last:t,sends:1,at:0,keep:!p.el.closest||!p.el.closest("nav.pager")};
}
function send(p){
follow(p);busy(p.el,false);
try{push(p.href)}catch(e){}
check();
}
function check(){
var w=watch;if(!w)return;
var t=now(),h=here();
if(!w.at){
if(h===w.key){w.at=t;if(!pend)settle()}
else if(h!==w.from){watch=null;if(!pend)settle();return}
}
keep();
if(watch!==w)return;
if(w.at){if(t-w.at>=HOLD)watch=null;return}
if(!push||w.sends>=SENDS)return;
var q=reqs(w.key,w.last);
if(q.fly)return;
if(q.s?t-q.s>=STALL:t-w.last>=RETRY){w.last=t;w.sends++;try{push(w.p.href)}catch(e){}check()}
}
function keep(){
var w=watch;
if(!w||!w.keep||inputs!==w.p.inputs)return;
var y=w.p.y;
if(Math.abs(scrollY()-y)<=1)return;
var ih=W.innerHeight||0,lack=Math.ceil(y+ih-ownHeight());
if(lack>room()){setRoom(lack);mine=true}
try{W.scrollTo({left:0,top:y,behavior:"instant"})}catch(e){W.scrollTo(0,y)}
}
function shrink(){
if(!mine||watch)return;
var reach=Math.ceil(scrollY()+(W.innerHeight||0)-ownHeight());
setRoom(reach>0?Math.min(room(),reach):0);
if(!room())mine=false;
}
function tick(){
poll=0;
if(off)return;
var p=pend;
if(p){
if(p.el.isConnected===false){if(push&&p.href){pend=null;send(p)}}
else if(R.hasAttribute(H)&&ready(p.el)){
if(p.miss>=MISSES&&push&&!p.form){pend=null;send(p)}
else if(p.miss<MISSES)replay(p);
}
}
check();
if(!off&&(pend||watch)&&!poll)poll=W.setTimeout(tick,POLL);
}
function again(p){
if(p.form){var s=p.submitter&&p.submitter.form===p.el?p.submitter:undefined;
if(typeof p.el.requestSubmit==="function")p.el.requestSubmit(s);else p.el.submit()}
else p.el.click();
}
function replay(p){
pend=null;busy(p.el,false);
follow(p);
replaying=p;p.taken=!p.form;
try{again(p)}finally{replaying=null}
if(pend||!p.taken)watch=null;
if(!pend&&!watch)settle();
check();
}
function expire(){
timer=0;
var w=watch,p=pend||(w&&!w.at?w.p:null);
if(!p)return;
if(!pend&&reqs(w.key,w.t0).fly){timer=W.setTimeout(expire,RETRY);return}
off=true;W.clearTimeout(poll);poll=0;pend=null;watch=null;
busy(p.el,false);
if(p.form&&!p.href){if(p.el.isConnected!==false)again(p)}
else{if(W.__kKeepScroll)W.__kKeepScroll(p.href);W.location.assign(p.href)}
}
function formHref(f,s){
var u=new W.URL(f.getAttribute("action")||W.location.href,W.location.href);
var q=new W.URLSearchParams(),fd=new W.FormData(f,s||undefined);
fd.forEach(function(v,k){if(typeof v==="string")q.append(k,v)});
u.search=q.toString();u.hash="";
return u.pathname+u.search;
}
["wheel","touchmove","keydown","pointerdown"].forEach(function(n){W.addEventListener(n,function(){inputs++},{capture:true,passive:true})});
W.addEventListener("scroll",function(){if(off)return;if(watch)keep();else shrink()},{passive:true});
D.addEventListener("click",function(e){
if(off)return;
if(replaying)return;
var p=toggleLink(e);
var t=e.target,a=t&&t.closest?t.closest("a[href]"):null;
if(a&&!(watch&&key(a.getAttribute("href"))===watch.key))drop();
if(!p)return;
if(ready(p.el))return;
e.preventDefault();e.stopImmediatePropagation();
p.miss=0;pick(p.el);hold(p,true);
},true);
W.addEventListener("click",function(e){
if(off||e.defaultPrevented)return;
var p=toggleLink(e);
if(!p)return;
e.preventDefault();
var re=replaying&&replaying.el===p.el;
if(re){p.miss=replaying.miss+1;p.y=replaying.y;p.inputs=replaying.inputs}else p.miss=1;
hold(p,!re);
});
D.addEventListener("submit",function(e){
if(off)return;
var f=e.target;
if(!f||f.tagName!=="FORM"||!marked(f))return;
if((f.getAttribute("method")||"get").toLowerCase()!=="get")return;
if(f.target&&f.target!=="_self")return;
if(replaying&&replaying.el===f)return;
drop();
if(ready(f))return;
e.preventDefault();e.stopImmediatePropagation();
var h=null;try{h=formHref(f,e.submitter)}catch(x){}
hold({el:f,form:true,submitter:e.submitter||null,href:h,miss:0},true);
},true);
W.addEventListener("submit",function(e){
if(replaying&&replaying.el===e.target)replaying.taken=e.defaultPrevented;
});
D.addEventListener("change",function(e){
if(off)return;
var t=e.target;
if(!t||t.tagName!=="SELECT"||!t.hasAttribute(T)||ready(t))return;
picks=picks.filter(function(p){return p.el!==t});
picks.push({el:t,value:t.value});
},true);
W.__kToggle={
hydrated:function(fn){
if(typeof fn==="function")push=fn;
R.setAttribute(H,"");
if(pend&&!poll)poll=W.setTimeout(tick,0);
},
take:function(el){
for(var i=0;i<picks.length;i++)if(picks[i].el===el){var v=picks[i].value;picks.splice(i,1);return v}
return null;
}
};
}`;

/** The <head> script. */
export const TOGGLE_GUARD_SCRIPT = `(${TOGGLE_GUARD_FN})(window,document,${TOGGLE_GUARD_MS});`;

/** The script's API on this window, if it ran. */
export function toggleGuard(): ToggleGuardApi | undefined {
  return typeof window === "undefined" ? undefined : (window as unknown as { __kToggle?: ToggleGuardApi }).__kToggle;
}
