// The one way a skeleton gives way to its content (K-476, decision 0528). A plain module, so the
// server layout can put REVEAL_SCRIPT in <head>; components/Reveal.tsx is the client side.
//
// A skeleton is any element with data-skeleton: a page skeleton (components/PageSkeleton.tsx, from
// PageLoading or a loading.tsx) or an in-page placeholder (the side panel's lines, the alert
// bell's loading line). Each is "armed" once: as the HTML parser adds it (a streamed loading.tsx,
// before React hydrates) or from its React ref (components/Reveal.tsx). While armed, it records
// where it is on screen every frame. When it leaves the document:
//
// - if it was on screen for at least one painted frame, the elements that took its place in the
//   same parent and draw a box (not a hidden metadata <div>) fade in (REVEAL_CLASS_IN), and the part of the skeleton that was in the window is
//   put back over them, at the same place on screen, fading out (REVEAL_CLASS_OUT): a cross-fade,
//   not a cut;
// - if it was never painted (content arrived first), nothing fades, except on a document still being
//   received: its first picture is the frame with the page fading in, never the whole page in one
//   frame (K-1238, decision 1005);
// - if another skeleton took its place (PageLoading's, then a loading.tsx's), nothing fades and
//   the new one counts as painted;
// - under prefers-reduced-motion, nothing fades.
//
// Only a skeleton leaving starts a fade, so a pager, a filter, a sort, or a live refresh, which
// change a page in place with no skeleton, never fade.

/** The fade's length, inside the 150 to 250 ms the shared motion uses. */
export const REVEAL_MS = 220;
/** The shared easing curve (the segmented thumbs, the menu highlights). */
export const REVEAL_EASE = "cubic-bezier(0.32, 0.72, 0, 1)";
/** On the content that replaced a skeleton, for one fade. */
export const REVEAL_CLASS_IN = "k-reveal-in";
/** On the skeleton, put back over the content for one fade. */
export const REVEAL_CLASS_OUT = "k-reveal-out";

/**
 * Runs in <head> before the body is parsed. Defines window.__kReveal(el, fromReact), and until
 * DOMContentLoaded arms each data-skeleton element the parser adds. ES5, no dependencies.
 */
export const REVEAL_SCRIPT = `(function(){
var D=document,W=window;
if(W.__kReveal||!W.MutationObserver)return;
var IN="${REVEAL_CLASS_IN}",OUT="${REVEAL_CLASS_OUT}",MS=${REVEAL_MS};
function reduced(){return !!(W.matchMedia&&W.matchMedia("(prefers-reduced-motion: reduce)").matches)}
function box(sk){var p=sk.firstElementChild;return p&&p.classList.contains("sk-pin")?p:sk}
function skeletonIn(n){return n.hasAttribute("data-skeleton")?n:n.querySelector("[data-skeleton]")}
function once(el,cls){
el.classList.add(cls);
var done=function(e){if(e&&e.target!==el)return;el.removeEventListener("animationend",done);clearTimeout(t);
if(cls===OUT){if(el.parentNode)el.parentNode.removeChild(el)}else el.classList.remove(cls)};
var t=setTimeout(done,MS+200);
el.addEventListener("animationend",done);
}
function leave(sk,st,recs){
var added=[],i,j,n;
for(i=0;i<recs.length;i++)for(j=0;j<recs[i].addedNodes.length;j++){n=recs[i].addedNodes[j];
if(n.nodeType===1&&n.isConnected&&n.parentNode===st.parent&&!/^(SCRIPT|STYLE|LINK|TEMPLATE)$/.test(n.tagName)&&n.getClientRects().length)added.push(n)}
for(i=0;i<added.length;i++){var next=skeletonIn(added[i]);
if(next){if(st.frames>=2){if(next.__kReveal)next.__kReveal.frames=2;else next.__kRevealPainted=1}return}}
if(!added.length||reduced()||!(st.frames>=2||st.first))return;
for(i=0;i<added.length;i++)once(added[i],IN);
if(!(st.frames>=2)||!st.rect)return;
var r=st.rect,top=Math.max(r.top,0),h=Math.min(r.bottom,innerHeight)-top;
if(h<=0||r.width<=0)return;
var host=st.react&&st.parent.isConnected?st.parent:D.body;
sk.removeAttribute("id");sk.removeAttribute("aria-busy");sk.removeAttribute("data-skeleton");
sk.removeAttribute("role");sk.setAttribute("aria-hidden","true");sk.setAttribute("inert","");
var s=sk.style;s.top="0px";s.left="0px";s.width=r.width+"px";s.height=h+"px";
once(sk,OUT);
host.appendChild(sk);
var at=sk.getBoundingClientRect();
s.top=(top-at.top)+"px";s.left=(r.left-at.left)+"px";
sk.scrollTop=top-r.top;
}
function arm(sk,react){
if(!sk||sk.nodeType!==1)return;
if(sk.__kReveal){if(react)sk.__kReveal.react=1;return}
var st=sk.__kReveal={frames:sk.__kRevealPainted?2:0,rect:null,parent:sk.parentNode,react:react?1:0,first:!react&&D.readyState==="loading"};
function tick(){if(!sk.isConnected)return;st.rect=box(sk).getBoundingClientRect();st.parent=sk.parentNode;
requestAnimationFrame(function(){st.frames++;tick()})}
tick();
var mo=new MutationObserver(function(recs){if(sk.isConnected)return;mo.disconnect();
try{leave(sk,st,recs)}catch(e){}});
mo.observe(D.documentElement,{childList:true,subtree:true});
}
W.__kReveal=arm;
if(D.readyState==="loading"){
var po=new MutationObserver(function(recs){for(var i=0;i<recs.length;i++)for(var j=0;j<recs[i].addedNodes.length;j++){
var n=recs[i].addedNodes[j];if(n.nodeType===1&&n.hasAttribute("data-skeleton"))arm(n,0)}});
po.observe(D.documentElement,{childList:true,subtree:true});
D.addEventListener("DOMContentLoaded",function(){po.disconnect()});
}
})();`;
