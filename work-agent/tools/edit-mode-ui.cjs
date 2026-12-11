// op215 r2: a two-way mode switch at the top of the PPT panel — "create from scratch" vs "edit my own deck".
// Runs on the op204 panel output (sha 9672eb7d...). usage: node edit-mode-ui.cjs <input index.html> <output index.html>
//
// Why the switch only writes a draft instead of setting the mode directly:
// the panel can only read `current_requirements` (host-pushed, read-only) — there is no panel→brief write path.
// The brief is owned by the agent. So the control reflects the REAL mode from the requirements payload and,
// when the user picks "edit my own deck", puts one short intent line into the composer via MCP-UI ui/message.
// If the host does not accept ui/message, the note falls back to telling the user exactly what to type.
const fs = require('fs'), crypto = require('crypto');
const [input, output] = process.argv.slice(2);
const raw = fs.readFileSync(input), sha = x => crypto.createHash('sha256').update(x).digest('hex');
const BASE = '9672eb7d5c05913c920be479441b11f4cdf93a2e7a4ac1cdd9b8557edc52df8d';
if (sha(raw) !== BASE) throw Error('Actual panel baseline changed: ' + sha(raw));
let html = raw.toString('utf8');

const CODE = String.raw`
function __op215L(zh,en){return document.documentElement.lang==="en"?en:zh}
function __op215Req(){var v=window.__wuyu79Requirements;return v&&typeof v==="object"&&v.values&&typeof v.values==="object"?v:null}
function __op215State(){
 var req=__op215Req(), mode=(req&&req.values&&req.values.task_mode)||"";
 var snap=(window.m&&window.m.snapshot)||{}, mats=(snap.materials||[]).filter(function(a){return (!a.role||a.role==="material")&&a.status==="completed"}), pages=snap.pages||[];
 return {mode:mode,started:mats.length>0||pages.length>0};
}
function __op215Mode(){
 var st=__op215State(), isEdit=st.mode==="relayout";
 var cls=function(on,locked){return "op215-seg"+(on?" op215-on":"")+(locked?" op215-locked":"")};
 var seg=function(kind,label){var on=(kind==="edit")===isEdit, lock=st.started&&!on;
  return '<button type="button" class="'+cls(on,lock)+'" data-op215-mode="'+kind+'"'+(lock?' disabled':'')+'>'+$(label)+'</button>'};
 var note;
 if(st.started){ note=__op215L("这个任务已经开始了，要换模式请新建一个任务。","This task already started. Start a new task to change mode."); }
 else if(isEdit){ note=__op215L("只接 PPTX：16:9、≤20 MiB、1–80 页、不能有隐藏页。上传后原稿会逐页转图，你没指定的页原样保留。","PPTX only: 16:9, ≤20 MiB, 1–80 pages, no hidden slides. Your deck is converted page by page; pages you do not name stay as they are.")+
   (document.documentElement.lang==="en"?" ":"") + __op215L("到右侧「模板」标签点一次「用这份 PPT 做模板」，重画的页才会沿用原稿风格。","In the template tab, click “Use this presentation” once so redrawn pages follow your deck's own style."); }
 else { note=__op215L("选定后在本对话内生效。","Applies to this conversation."); }
 return '<div class="op215-modes" data-preview-key="op215-modes"><div class="op215-segbox">'+
  seg("create",__op215L("从零做一份 PPT","Create a new deck"))+seg("edit",__op215L("修改我的 PPT","Edit my deck"))+'</div>'+
  '<p class="op215-note">'+note+'</p></div>';
}
function __op215Note(text){
 var el=document.querySelector(".op215-modes .op215-note");if(!el)return;
 el.textContent=text;el.style.color="#b45309";
}
function __op215Send(text,fallback){
 var id="op215-"+Math.random().toString(36).slice(2), done=false;
 function finish(ok){if(done)return;done=true;window.removeEventListener("message",onMsg);if(!ok)__op215Note(fallback)}
 function onMsg(e){var d=e.data;if(!d||d.id!==id)return;finish(!(d.error||(d.result&&d.result.isError)))}
 window.addEventListener("message",onMsg);
 try{window.parent.postMessage({jsonrpc:"2.0",id:id,method:"ui/message",params:{role:"user",content:[{type:"text",text:text}]}},"*")}catch(e){finish(false);return}
 setTimeout(function(){finish(false)},2000);
}
function __op215Bind(){
 if(window.__op215Bound)return;window.__op215Bound=true;
 var style=document.createElement("style");
 style.textContent=".op215-modes{border:1px solid #dbe3ef;background:#f8fafc;border-radius:12px;padding:10px 12px;margin:0 0 10px}.op215-segbox{display:inline-flex;background:#eef2f7;border-radius:10px;padding:3px;gap:2px}.op215-seg{border:0;background:transparent;color:#475569;font-size:13px;line-height:1;padding:8px 14px;border-radius:8px;cursor:pointer;font-weight:500}.op215-seg.op215-on{background:#fff;color:#0f172a;box-shadow:0 1px 2px rgba(15,23,42,.12)}.op215-seg.op215-locked{opacity:.45;cursor:not-allowed}.op215-note{margin:8px 0 0;font-size:12px;line-height:1.5;color:#64748b}";
 document.head.appendChild(style);
 document.addEventListener("click",function(e){
  var b=e.target.closest("button[data-op215-mode]");if(!b||b.disabled)return;
  if(b.getAttribute("data-op215-mode")==="edit"){
   __op215Send(__op215L("我要修改我自己做过的 PPT：请按“重新排版”处理，我上传原稿后会指定要改哪几页，其余页保留原样。","I want to edit a deck I made: use the relayout flow. After I upload it, I will name the pages to change and keep the rest as they are."),
    __op215L("请在下方对话里说一句：我要修改我自己做过的 PPT。","Type in the conversation: I want to edit a deck I made."));
  }else{
   __op215Send(__op215L("我要从零做一份新的 PPT。","I want to create a new deck from scratch."),
    __op215L("请在下方对话里说一句：我要从零做一份新的 PPT。","Type in the conversation: I want to create a new deck."));
  }
 });
}
`;

const edits = [
  // 1) the switch sits above the panel tabs' card stack, next to the op204 own-template card
  ['</nav>\n ${__op204Card()}${__wuyuTemplateWatchNotice()}',
   '</nav>\n ${__op215Mode()}${__op204Card()}${__wuyuTemplateWatchNotice()}'],
  // 2) definitions must exist before the render function runs
  ['function O$(){', CODE + 'function O$(){__op215Bind();'],
  // 3) the two mode labels in the requirements panel said something else entirely
  ["task_relayout: ['基于资料创作', 'Create from materials']", "task_relayout: ['修改我的 PPT', 'Edit my deck']"],
  ["task_create: ['从想法创作', 'Create from an idea']", "task_create: ['从零创作', 'Create from scratch']"],
];
for (const [from, to] of edits) {
  const hits = html.split(from).length - 1;
  if (hits !== 1) throw Error('Anchor not unique (' + hits + '): ' + from.slice(0, 70));
  html = html.replace(from, () => to);
}
if (!html.includes('__op215Mode()') || !html.includes('__op215Bind()')) throw Error('Patch did not apply');
fs.mkdirSync(require('path').dirname(output), { recursive: true });
fs.writeFileSync(output, html);
console.log(JSON.stringify({ before: sha(raw), after: sha(html), bytes: html.length }));
