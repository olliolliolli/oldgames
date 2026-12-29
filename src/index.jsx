import React,{useState,useEffect,useRef,useMemo,useCallback} from "react"
import {call,definePlugin,routerHook,addEventListener,removeEventListener,toaster} from "@decky/api"
import {Focusable,DialogButton,TextField,ToggleField,ConfirmModal,ModalRoot,showModal,showContextMenu,Menu,MenuItem,Field,PanelSection,PanelSectionRow,ButtonItem,ProgressBarWithInfo,Navigation} from "@decky/ui"
const route="/oldgames-library"
const PREFERRED_CHILD=4 // NavEntryPositionPreferences.PREFERRED_CHILD
// Стилі без !important: специфічність .og.og button.x (0,3,1) перемагає DialogButton Steam, а фокус (.gpfocus) лишається видимим
const css=`
.og{position:absolute;inset:0;box-sizing:border-box;padding:40px 0 44px;display:flex;flex-direction:row;background:linear-gradient(115deg,#1b1330,#14101f 45%,#140f1d);color:#faf8ff;font-size:clamp(14px,1.55vw,18px);--gold:#ffb32e;--muted:#c9bddc;--teal:#61e5ce;--bad:#ff8a73}
.og *,.ogm *{box-sizing:border-box}
.og svg,.ogm svg{width:1.3em;height:1.3em;flex:none;vertical-align:middle}
.og .label,.og .ell,.ogm .ell{flex:1 1 auto;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.og .nav{width:clamp(200px,22vw,240px);flex:none;min-height:0;padding:1.2vw .7vw;display:flex;flex-direction:column;gap:.35vw;border-right:1px solid #b889fd30;background:#1a0f2bcc}
.og .brand{font-size:clamp(18px,2vw,24px);display:flex;align-items:center;font-weight:850;gap:.6vw;margin:.2vw .4vw 1vw;white-space:nowrap;overflow:hidden}
.og .brand svg{width:clamp(26px,2.6vw,34px);height:clamp(26px,2.6vw,34px)}
.og.og button.tab{display:flex;align-items:center;gap:.6vw;width:100%;min-width:0;height:clamp(40px,4.3vw,52px);margin:0;padding:0 .7vw 0 1vw;border-radius:6px;background:transparent;box-shadow:none;color:#eee8f7;font-size:clamp(14px,1.5vw,17px);font-weight:550;position:relative;justify-content:flex-start;text-align:left;line-height:1.2}
.og.og button.tab.active{color:#fff;font-weight:750;background:#ffffff12}
.og .tab .mark4{position:absolute;left:0;top:22%;bottom:22%;width:4px;border-radius:2px;background:var(--gold)}
.og.og button.tab.gpfocus{background:#e9e6f0;color:#1a1024}
.og .tab em{flex:none;font-size:clamp(11px,1.15vw,14px);min-width:1.7em;height:1.7em;display:inline-grid;place-items:center;padding:0 .4em;border-radius:1em;font-style:normal;font-weight:700;background:#ffffff26;line-height:1}
.og .mini{margin-top:auto;padding:.6vw;font-size:clamp(12px,1.3vw,15px);color:var(--muted);display:flex;flex-direction:column;gap:.35vw;min-width:0}
.og .mini .row{gap:.5vw}
.og .track,.ogm .track{height:max(4px,.5vw);border-radius:1vw;background:#ffffff1f;overflow:hidden;flex:none}
.og .track i,.ogm .track i{display:block;height:100%;background:var(--teal,#61e5ce);transform-origin:left;transition:transform .4s linear}
.og .stage{flex:1;min-width:0;min-height:0;display:flex;flex-direction:column;padding:1vw 1.6vw 0}
.og .row,.ogm .row{display:flex;gap:.8vw;align-items:center;flex:none;min-width:0}
.og .searchbox{flex:1;min-width:0}
.og.og button.action,.ogm.ogm button.action{display:flex;align-items:center;justify-content:center;gap:.6vw;min-height:clamp(40px,4vw,48px);height:auto;width:auto;min-width:0;margin:0;padding:.4vw 1.1vw;border-radius:6px;background:#2a1d3d;box-shadow:inset 0 0 0 1px #cab8ff55;color:#faf8ff;font-size:inherit;line-height:1.2;white-space:nowrap;text-transform:none}
.og.og button.action.gpfocus,.ogm.ogm button.action.gpfocus{background:#e9e6f0;color:#1a1024;box-shadow:none}
.og.og button.primary,.ogm.ogm button.primary{background:linear-gradient(155deg,#ffc14a,#ff9812);color:#230f09;font-weight:750;box-shadow:inset 0 0 0 1px #ffe292}
.og.og button.primary.gpfocus,.ogm.ogm button.primary.gpfocus{background:#fff3d6;color:#230f09;box-shadow:0 0 0 3px #fff,0 6px 18px #0008;transform:scale(1.03)}
.ogm.ogm button.danger{background:#7a2230;color:#fff;box-shadow:none}
.ogm.ogm button.danger.gpfocus{background:#ffd9d2;color:#3a0a10}
.og.og button.chosen,.ogm.ogm button.chosen{box-shadow:inset 0 0 0 2px var(--gold,#ffb32e);color:#ffbe52}
.og.og button.chosen.gpfocus,.ogm.ogm button.chosen.gpfocus{color:#5a3200}
.og .hero{position:relative;isolation:isolate;flex:0 0 46%;min-height:0;margin:.8vw -1.6vw .2vw;overflow:hidden;background:#160d25}
.og .scene{position:absolute;top:0;right:0;width:85%;height:100%;object-fit:cover;object-position:55% 48%;z-index:-3;transition:opacity .3s}
.og .hero:before{content:"";position:absolute;inset:0;z-index:-1;background:linear-gradient(90deg,#160f22 1%,#160f22ea 22%,#160f2270 49%,transparent 80%),linear-gradient(0deg,#160f22 0%,transparent 32%)}
.og .hero.skeleton{background:linear-gradient(90deg,#1d1530,#251b3a,#1d1530)}
.og .copy{display:flex;flex-direction:column;justify-content:flex-end;height:100%;padding:0 2.2vw 1.3vw;gap:.7vw}
.og .logoBox{height:clamp(64px,8.5vw,110px);display:flex;align-items:flex-end;max-width:62%;min-width:0}
.og .gameLogo{max-height:100%;max-width:100%;object-fit:contain;object-position:left bottom;filter:drop-shadow(0 3px 6px #100a20)}
.og h1{font-size:clamp(26px,3.2vw,36px);font-weight:900;line-height:1.12;padding-bottom:.06em;margin:0;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;overflow-wrap:anywhere}
.og .meta{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:70%;color:#eee9f8}
.og.og button.fav{width:clamp(40px,4.15vw,52px);padding:0}
.og .shelf{min-height:0;flex:1;display:flex;flex-direction:column;overflow:hidden;padding-bottom:.4vw}
.og .heading{display:flex;align-items:center;gap:1vw;margin:.5vw 0 .2vw;min-width:0}
.og .heading strong{font-size:clamp(17px,1.9vw,22px);border-left:4px solid var(--gold);padding-left:.7vw;line-height:1.15;white-space:nowrap}
.og .heading small{flex:1;min-width:0;text-align:right;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.og .strip{min-height:0;display:flex;gap:1vw;flex:1;overflow-x:auto;overflow-y:hidden;padding:.7vw;scrollbar-width:none}
.og .strip::-webkit-scrollbar{display:none}
.og.og button.tile,.og .skel{display:block;position:relative;flex:0 0 calc((100% - 5.4vw)/5);height:100%;min-width:0;margin:0;padding:0;border-radius:6px;overflow:hidden;background:#291e43;box-shadow:none}
.og .skel{background:linear-gradient(90deg,#241a36,#2e2244,#241a36)}
.og .tile img{display:block;height:100%;width:100%;object-fit:cover}
.og.og button.tile.gpfocus{outline:3px solid var(--gold);outline-offset:2px;transform:scale(1.04);background:#291e43}
.og.og button.tile.selected:not(.gpfocus){box-shadow:inset 0 -4px 0 var(--gold)}
.og .tile mark{position:absolute;right:.4vw;bottom:.45vw;border-radius:1em;background:#120d20e0;color:#ffbe50;padding:.15em .5em;font-size:clamp(12px,1.2vw,15px);line-height:1.2}
.og .tile .more{display:grid;place-items:center;height:100%;color:#fff}
.og .crumb{flex:none;margin:.2vw 0 .6vw;color:var(--muted);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:clamp(12px,1.3vw,15px)}
.og .detail{flex:1;min-height:0;display:flex;gap:2.2vw}
.og .side{width:28%;flex:none;min-width:0;overflow:hidden}
.og .side img{display:block;width:100%;border-radius:6px;margin-bottom:.8vw}
.og .side p{margin:.25vw 0;overflow-wrap:anywhere}
.og .actions,.og .scroll{flex:1;min-width:0;min-height:0;overflow-y:auto;display:flex;flex-direction:column;gap:.7vw;padding:.5vw .5vw 4vw;-webkit-mask-image:linear-gradient(#000 0,#000 calc(100% - 2.5vw),transparent);mask-image:linear-gradient(#000 0,#000 calc(100% - 2.5vw),transparent)}
.og .actions h2,.og .scroll h2{margin:0;font-size:clamp(20px,2.4vw,30px);line-height:1.15;overflow-wrap:anywhere}
.og .actions h3,.og .scroll h3{margin:.6vw 0 0;font-size:clamp(15px,1.7vw,20px)}
.og.og .actions button.action,.og.og .scroll button.action{width:100%;justify-content:flex-start;white-space:normal;text-align:left}
.og.og .actions button.primary{justify-content:center}
.og.og button.picker{justify-content:space-between}
.og .picker .v{color:#ffd79a;max-width:60%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:none}
.og.og button.picker.gpfocus .v{color:#5a3200}
.og .two,.ogm .two{display:flex;flex-direction:column;min-width:0;text-align:left;gap:.15em;flex:1}
.og .two b,.og .two small,.ogm .two b,.ogm .two small{overflow-wrap:anywhere}
.og .note{padding:.6vw .9vw;background:#392345;border-radius:6px;overflow-wrap:anywhere;line-height:1.3}
.og .err,.ogm .err{color:var(--bad,#ff8a73);overflow-wrap:anywhere}
.og small,.ogm small{color:var(--muted,#c9bddc);font-size:clamp(12px,1.3vw,15px);line-height:1.3}
.og.og .gpfocus small,.ogm.ogm .gpfocus small{color:#4a3b5c}
.og .empty{flex:1;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:1vw;text-align:center;padding:2vw}
.og .task{display:flex;gap:1vw;align-items:stretch;flex:none}
.og.og button.taskMain{flex:1;min-width:0;display:flex;gap:1vw;padding:.8vw;height:auto;margin:0;text-align:left;justify-content:flex-start;white-space:normal;border-radius:6px;background:#241933;box-shadow:inset 0 0 0 1px #cab8ff40;color:#faf8ff;font-size:inherit}
.og.og button.taskMain.gpfocus{background:#e9e6f0;color:#1a1024}
.og .taskMain img{width:clamp(70px,8vw,110px);aspect-ratio:2/3;object-fit:cover;border-radius:4px;flex:none;align-self:flex-start}
.og .taskBody{flex:1;min-width:0;display:flex;flex-direction:column;gap:.45vw}
.og .taskHead{display:flex;gap:1vw;align-items:baseline;min-width:0}
.og .taskHead b{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.og .stages{display:flex;flex-wrap:wrap;gap:.3vw 1vw;list-style:none;margin:0;padding:0;font-size:clamp(12px,1.3vw,15px);color:var(--muted)}
.og .stages li:before{content:"○ "}
.og .stages li.ok{opacity:.65}.og .stages li.ok:before{content:"✓ "}
.og .stages li.now{color:var(--teal);font-weight:700}.og .stages li.now:before{content:"● "}
.og .stages li.bad{color:var(--bad)}.og .stages li.bad:before{content:"✕ "}
.og.og .gpfocus .stages li.now{color:#0b6e5f}
.og .taskBtns{display:flex;flex-direction:column;gap:.6vw;justify-content:center;flex:none}
.ogm{display:flex;flex-direction:column;gap:10px;color:#eee;min-width:0}
.ogm h2{margin:0 0 4px;overflow-wrap:anywhere;line-height:1.2}
.ogm p{margin:0;overflow-wrap:anywhere}
.ogm .list{max-height:38vh;overflow-y:auto;display:flex;flex-direction:column;gap:6px;padding:2px}
.ogm .line{display:flex;gap:12px;align-items:baseline;min-width:0}
.ogm .line .two{flex:1}
.ogm .line b.n{font-variant-numeric:tabular-nums;white-space:nowrap;flex:none}
.ogm .btns{display:flex;gap:10px;justify-content:flex-end;margin-top:6px}
.ogm .chips{display:flex;flex-wrap:wrap;gap:8px}
.ogm .warn{color:#ffd08a}
.ogm.ogm button.rowbtn{display:flex;width:100%;justify-content:flex-start;text-align:left;white-space:normal;gap:12px}
.ogm.ogm button.rowbtn.dim{opacity:.65}
`
const paths={
 pad:"M7 6h10c3 0 4 5 5 11 0 3-3 3-5 0l-2-2H9l-2 2c-2 3-5 3-5 0C3 11 4 6 7 6ZM6 10h4M8 8v4M15 11h.2M18 9h.2",
 disk:"M3 14l3-9h12l3 9v5H3zM3 14h18M16 16.5h2",
 down:"M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5",
 heart:"M12 21 3 12C-2 4 8 1 12 7c4-6 14-3 9 5z",
 gear:"M10 2h4l1 3 3-1 2 3-1 3 3 1v3l-3 1 1 3-3 2-3-1-1 3h-3l-1-3-3 1-2-3 1-3-3-1v-3l3-1-1-3 3-2 3 1zM15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0",
 search:"M16 16l5 5M18 10a8 8 0 1 1-16 0 8 8 0 1 1 16 0",
 filter:"M2 4h20l-8 9v7l-4-2v-5z",sort:"M6 20V4L2 8m4-4 4 4M18 4v16l-4-4m4 4 4-4",play:"M6 3l15 9-15 9z"
}
function Icon({name,fill=false}){return <svg viewBox="0 0 24 24" fill={fill?"currentColor":"none"} stroke="currentColor" strokeWidth="1.85" strokeLinejoin="round" strokeLinecap="round"><path d={paths[name]}/></svg>}
function Brand(){return <div className="brand"><svg viewBox="0 0 40 40"><path fill="#ac79c6" d="M1 7 9 2v25l-8 5z"/><rect x="8" y="2" width="30" height="27" rx="3" fill="#ffce96"/><rect x="11" y="5" width="24" height="18" rx="2" fill="#271932"/><path d="M15 10h3v3h-3zm12 0h3v3h-3zm-9 5h9v3h-9z" fill="#ffb124"/><path d="M8 30h30v4H8zM4 36h31v3H4z" fill="#ffc985"/><path stroke="#6b3542" strokeWidth="2" d="M25 26h8"/></svg>OldGames</div>}
Object.assign(paths,{
 dots:"M5 12h.01M12 12h.01M19 12h.01",trash:"M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13",ext:"M14 4h6v6M20 4l-9 9M18 14v6H4V6h6",
 gearS:"M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6ZM19 12l2-1-1-3-2 .3-1.5-1.5L17 5l-3-1-1 2h-2L10 4 7 5l.5 2.3L6 8.8 4 8.5 3 11.5l2 .5v2l-2 .5 1 3 2-.3 1.5 1.5L7 21l3 1 1-2h2l1 2 3-1-.5-2.3 1.5-1.5 2 .3 1-3-2-.5z",
 retry:"M4 12a8 8 0 1 0 2.3-5.6M4 4v4h4"
})
const size=x=>!x?"0 МіБ":x>=1024**3?(x/1024**3).toFixed(1).replace(".",",")+" ГіБ":x>=1048576?Math.round(x/1048576)+" МіБ":Math.max(1,Math.round(x/1024))+" КіБ"
const SECTIONS=["Каталог","Встановлені","Завантаження","Налаштування","Обране"],ICONS=["pad","disk","down","gear","heart"],ORDER_TABS=[0,1,4,2,3]
const RANKS={popular:"За популярністю",az:"За назвою",newest:"Спочатку нові",oldest:"Спочатку старі"}
const TECH={inno:"Inno Setup (тихе встановлення)",nsis:"NSIS (тихе встановлення)",msi:"Windows Installer (тихе встановлення)","installshield-iss":"InstallShield (тихе встановлення)",installshield:"InstallShield — потрібні ваші дії у вікні інсталятора",wise:"Wise — потрібні ваші дії у вікні інсталятора",unknown:"невідомий інсталятор — потрібні ваші дії у вікні"}
const SILENT=["inno","nsis","msi","installshield-iss"]
// Стан розділу/плитки між відкриттями маршруту (QAM не скидає вибір)
const mem={tab:0,focus:{},rows:[],n:1,more:false,term:"",order:"popular",genre:"",only:false,errors:0,loaded:false}
let lastState=null
const notify=(body,error=false)=>{try{toaster.toast({title:error?"OldGames · помилка":"OldGames",body:String(body).replace(/^Error: /,"")})}catch{}}
const split=p=>{const i=(p||"").lastIndexOf("/");return i<0?["",p||""]:[p.slice(0,i),p.slice(i+1)]}
const ext=url=>Navigation.NavigateToExternalWeb(url)
const gamePage=k=>"https://oldgamesdownload.com/game/"+k+"/"

function Tab({i,active,badge,go,tabRef}){
 return <DialogButton ref={active?tabRef:null} className={"tab"+(active?" active":"")} preferredFocus={active} onClick={()=>go(i)} onOKActionDescription="Розділ">
 {active&&<span className="mark4"/>}<Icon name={ICONS[i]}/><span className="label">{SECTIONS[i]}</span>{badge>0&&<em>{badge}</em>}</DialogButton>
}
function MiniStatus({t}){
 if(!t||t.finished)return null
 return <div className="mini"><div className="row"><span className="ell">{t.title}</span><b>{t.percent} %</b></div><div className="track"><i style={{transform:`scaleX(${(t.percent||0)/100})`}}/></div><span className="ell">{t.stage_name}</span></div>
}
// Кнопка-вибір (замість Dropdown з обрізаним значенням): штатне контекстне меню Steam
function Picker({label,value,options,onChange,autoFocus,disabled}){
 const ref=useRef(null)
 const cur=options.find(o=>o.data===value)
 return <DialogButton ref={ref} className="action picker" autoFocus={autoFocus} disabled={disabled} onClick={()=>showContextMenu(<Menu label={label}>{options.map(o=><MenuItem key={String(o.data)} disabled={o.disabled} onSelected={()=>onChange(o.data)}>{(o.data===value?"✓ ":"")+o.label}</MenuItem>)}</Menu>,ref.current||undefined)}>
 <span className="ell">{label}</span><span className="v">{cur?.label||"Виберіть"} ▾</span></DialogButton>
}
// Підтвердження з фокусом на безпечній кнопці
function AskModal({closeModal,title,text,ok,cancel,danger,res}){
 const done=v=>{closeModal?.();res(v)}
 return <ModalRoot bDestructiveWarning={danger} closeModal={()=>done(false)} onCancel={()=>done(false)}><div className="ogm">
 <h2>{title}</h2>{text&&<p>{text}</p>}
 <Focusable className="btns" flow-children="row"><DialogButton className="action" autoFocus onClick={()=>done(false)}>{cancel}</DialogButton><DialogButton className={"action "+(danger?"danger":"primary")} onClick={()=>done(true)}>{ok}</DialogButton></Focusable>
 </div></ModalRoot>
}
const ask=(title,text,ok,cancel="Скасувати",danger=false)=>new Promise(res=>showModal(<AskModal {...{title,text,ok,cancel,danger,res}}/>))

async function playGame(g,exe=g.exe){
 const info=await call("launch",g.key,exe)
 const id=await ensureShortcut(g,info)
 sync().catch(console.error)
 window.SteamClient.Apps.RunGame(((BigInt(id)<<32n)|0x2000000n).toString(),"",0,100)
 notify((info.mode==="installer"?"Запущено інсталятор":"Запуск")+" · "+info.proton+(info.fallback?" (вибраний Proton недоступний)":""))
 return info
}
// Самооновлення: GitHub Releases → штатне вікно Decky «Оновити OldGames до версії X?» (як у магазині)
async function updatePlugin(s,info){
 if(s?.task&&!s.task.finished){const m="Зачекайте завершення завантаження: оновлення перезапустить плагін і перерве задачу";info?.(m);notify(m,true);return}
 info?.("Перевіряю оновлення…")
 try{
 const u=await call("check_update",true)
 if(u.blocked){info?.(u.blocked);notify(u.blocked,true);return}
 if(!u.newer){info?.("У вас остання версія "+u.current);notify("У вас остання версія "+u.current);return}
 if(!window.DeckyBackend?.call)throw Error("Ця версія Decky не підтримує встановлення з плагіна")
 info?.("Доступна версія "+u.latest)
 if(!u.sha256)throw Error(u.blocked||"Реліз без SHA-256 — оновлення вимкнено")
 await window.DeckyBackend.call("utilities/install_plugin",u.url,"OldGames",u.latest,u.sha256,2) // 2 = InstallType.UPDATE
 }catch(e){const m=String(e).replace(/^Error: /,"");info?.(m);notify(m,true)}
}
function UpdateRow({s}){
 const [info,Info]=useState("")
 const active=s?.task&&!s.task.finished
 return <Field focusable={false} label={"Версія "+(s?.version||"")} description={info||(active?"Оновлення — після завершення завантаження":"Оновлення з GitHub (olliolliolli/oldgames)")}>
 <DialogButton className="action" disabled={active} onClick={()=>updatePlugin(s,Info)}>Перевірити оновлення</DialogButton></Field>
}
async function cancelTask(t){
 if(await ask("Скасувати встановлення «"+t.title+"»?","Завантажене (і частковий файл MEGA) буде видалено.","Скасувати встановлення","Продовжити",true))await call("cancel")
}

// ---------- задача: одна смуга з етапами
function TaskCard({t,s,onOpen,compact,autoFocus}){
 const g=s.games[t.key],i=t.stages.findIndex(x=>x.id===t.stage)
 const pic=g?.pic||mem.rows.find(r=>r.key===t.key)?.pic
 const head=t.error?"Помилка":t.finished?(t.warning?"Потрібна дія":"Готово"):t.percent+" %"
 return <Focusable className="task" flow-children="row">
 <DialogButton className="taskMain" autoFocus={autoFocus} onClick={onOpen} onOKActionDescription="Картка гри">
 {!compact&&pic&&<img src={pic} alt=""/>}
 <div className="taskBody">
 <div className="taskHead"><b>{t.title}</b><span>{head}</span></div>
 <div className="track"><i style={{transform:`scaleX(${(t.percent||0)/100})`,background:t.error?"#ff8a73":undefined}}/></div>
 {!compact&&<ol className="stages">{t.stages.map((x,j)=><li key={x.id} className={x.state==="done"?"ok":x.state==="error"?"bad":j===i&&!t.finished?"now":""}>{x.name}</li>)}</ol>}
 <small className={t.error?"err":""}>{t.error||t.status}</small>
 {t.paused_until>0&&!t.finished&&<small>MEGA обмежує анонімне завантаження ~5 ГБ за кілька годин. Завантажене збережено — продовжимо з того ж місця.</small>}
 {t.stage==="install"&&!t.finished&&<small>Інсталятор працює у фоні. Не вимикайте пристрій.</small>}
 {!compact&&(t.source||t.sha256)&&<small className="ell">{[t.source&&"Джерело: "+t.source,t.sha256&&"SHA-256: "+t.sha256.slice(0,16)+"…"].filter(Boolean).join(" · ")}</small>}
 {t.finished&&t.warning&&!t.error&&<small>{t.warning}</small>}
 </div></DialogButton>
 <div className="taskBtns">
 {t.paused_until>0&&!t.finished&&<DialogButton className="action primary" onClick={()=>call("resume_task").catch(e=>notify(e,true))}>Продовжити зараз</DialogButton>}
 {!t.finished&&<DialogButton className="action" onClick={()=>cancelTask(t).catch(e=>notify(e,true))}>Скасувати</DialogButton>}
 {t.finished&&!t.error&&g?.state==="ready"&&<DialogButton className="action primary" onClick={()=>playGame(g).catch(e=>notify(e,true))}><Icon name="play"/>Грати</DialogButton>}
 {t.error&&<DialogButton className="action" onClick={onOpen}><Icon name="retry"/>Повторити</DialogButton>}
 </div></Focusable>
}

// ---------- модалки
function FilterModal({closeModal,all,init,apply,catalog}){
 const [only,O]=useState(init.only),[genre,G]=useState(init.genre)
 const genres=["",...new Set(all.map(x=>x.genre).filter(Boolean))]
 const count=all.filter(r=>(!only||r.zip)&&(!genre||r.genre===genre)).length
 const set=(o,g)=>{O(o);G(g);apply(o,g)}
 return <ModalRoot closeModal={closeModal} onCancel={closeModal}><div className="ogm">
 <h2>Фільтри</h2>
 {catalog&&<ToggleField label="Лише готові до встановлення" description="Ігри з файлом, який OldGames встановить сам" checked={only} onChange={v=>set(v,genre)}/>}
 <small>Жанри серед завантажених карток</small>
 <Focusable className="chips" flow-children="grid">{genres.map(x=><DialogButton key={x||"*"} className={"action"+(x===genre?" chosen":"")} onClick={()=>set(only,x)}>{x||"Усі жанри"}</DialogButton>)}</Focusable>
 <Focusable className="btns" flow-children="row"><DialogButton className="action" onClick={()=>set(false,"")}>Скинути</DialogButton><DialogButton className="action primary" onClick={()=>closeModal()}>Показати · {count}</DialogButton></Focusable>
 </div></ModalRoot>
}
function ExeModal({closeModal,g,list,done}){
 return <ModalRoot closeModal={closeModal} onCancel={closeModal}><div className="ogm">
 <h2>Файл запуску · {g.title}</h2>
 <Focusable className="list" flow-children="column">{list.map(x=><DialogButton key={x.path} autoFocus={x.path===g.exe||(!g.exe&&x===list[0])} className={"action rowbtn"+(x.installer||x.uninstaller?" dim":"")} onClick={async()=>{try{await call("set_exe",g.key,x.path);closeModal();done?.()}catch(e){notify(e,true)}}}>
 <span className="two"><b>{(x.path===g.exe?"✓ ":"")+x.name}</b><small>{x.dir||"корінь теки гри"}{x.installer?" · інсталятор":x.uninstaller?" · видалення":""}</small></span><b className="n">{size(x.size)}</b></DialogButton>)}</Focusable>
 {!list.length&&<p>EXE не знайдено</p>}
 <div className="btns"><DialogButton className="action" onClick={closeModal}>Закрити</DialogButton></div>
 </div></ModalRoot>
}
async function chooseExe(g,done){
 const list=await call("programs_info",g.key)
 showModal(<ExeModal g={g} list={list} done={done}/>)
}
function ImportModal({closeModal,detail,data,install}){
 return <ModalRoot closeModal={closeModal} onCancel={closeModal}><div className="ogm">
 <h2>Імпорт з ~/Downloads</h2>
 <p>Архів буде встановлено як «{detail.title}». Показано лише ZIP, схожі на гру{data.hidden?" · приховано інших архівів: "+data.hidden:""}.</p>
 <Focusable className="list" flow-children="column">{data.items.map((x,i)=><DialogButton key={x.name} autoFocus={i===0} className="action rowbtn" onClick={async()=>{if(await ask("Встановити «"+x.name+"» як «"+detail.title+"»?",x.match?"Назва архіву схожа на цю гру.":"Увага: назва архіву не схожа на цю гру.","Встановити")){closeModal();install(x.name)}}}>
 <span className="two"><b>{x.name}</b><small>{x.match?"Схоже на цю гру":"Інша назва"} · {x.games} файлів гри</small></span><b className="n">{size(x.size)}</b></DialogButton>)}</Focusable>
 {!data.items.length&&<p>Підходящих архівів немає. Покладіть ZIP гри в ~/Downloads.</p>}
 <div className="btns"><DialogButton className="action" onClick={closeModal}>Закрити</DialogButton></div>
 </div></ModalRoot>
}
function UninstallModal({closeModal,plan,after}){
 const [keep,Keep]=useState(plan.saves.length>0),[busy,B]=useState(false),[err,E]=useState("")
 const groups=[]
 for(const i of plan.items){const lab=i.label==="Обкладинка Steam"?"Ярлик Steam і обкладинки":i.label==="Скрипт запуску"||i.label==="Значок ярлика"||i.label==="Маркер пошуку гри"?"Скрипт запуску і значок":i.label
 const g=groups.find(x=>x.label===lab);if(g){g.size+=i.size;g.n++}else groups.push({label:lab,size:i.size,path:i.kind==="game"?i.path:"",n:1})}
 if(!groups.some(x=>x.label==="Ярлик Steam і обкладинки")&&plan.appid&&plan.steam_owned)groups.push({label:"Ярлик Steam",size:0,path:"",n:1})
 if(plan.appid&&!plan.steam_owned)groups.push({label:"Ярлик Steam не підтверджено як ярлик OldGames — його й обкладинки не чіпатимемо",size:0,path:"",n:1})
 groups.push({label:"Записи OldGames (бібліотека, обране, колекція)",size:0,path:"",n:1})
 async function run(){
 B(true);E("")
 try{
 let r
 try{r=await call("uninstall",plan.key,keep,false)}
 catch(e){
 if(!String(e).includes("NO_SAVES"))throw e
 if(!await ask("Збережень не знайдено","OldGames не знайшов файлів збережень цієї гри (вони можуть бути в нестандартному місці). Видалити гру без копії?","Видалити без копії","Скасувати",true)){B(false);return}
 r=await call("uninstall",plan.key,keep,true)
 }
 if(r.steam_owned)await removeFromSteam(plan.appid)
 closeModal?.()
 notify("Гру видалено · звільнено "+size(r.freed)+(r.saves?" · копія збережень: "+r.saves:"")+(plan.appid&&!r.steam_owned?" · ярлик Steam не підтверджено як ярлик OldGames — його не чіпали":""))
 after?.()
 }catch(e){E(String(e).replace(/^Error: /,"").replace("NO_SAVES: ",""));B(false)}
 }
 return <ModalRoot bDestructiveWarning closeModal={()=>!busy&&closeModal()} onCancel={()=>!busy&&closeModal()}><div className="ogm">
 <h2>Видалити «{plan.title}»?</h2>
 <p>Буде видалено (звільниться {size(plan.total)}):</p>
 <div className="list">{groups.map(x=><div className="line" key={x.label}><span className="two"><span>• {x.label}{x.n>1&&x.label.startsWith("Ярлик")?" ("+x.n+")":""}</span>{x.path&&<small>{x.path}</small>}</span>{x.size>0&&<b className="n">{size(x.size)}</b>}</div>)}</div>
 <p className="warn">⚠ {plan.warning}</p>
 {plan.saves.length?<ToggleField label="Зберегти копію збережень" description={"Файлів: "+plan.saves.length+" → ~/Games/OldGames/saves"} checked={keep} onChange={Keep}/>:<small>Збережень не знайдено</small>}
 {plan.busy&&<p className="err">Для цієї гри триває задача — спершу скасуйте її.</p>}
 {err&&<p className="err">{err}</p>}
 <Focusable className="btns" flow-children="row"><DialogButton className="action" autoFocus disabled={busy} onClick={()=>closeModal()}>Скасувати</DialogButton>
 <DialogButton className="action danger" disabled={busy||plan.busy} onClick={run}><Icon name="trash"/>{busy?"Видаляю…":"Видалити "+size(plan.total)}</DialogButton></Focusable>
 </div></ModalRoot>
}
async function startUninstall(g,after){
 const plan=await call("uninstall_plan",g.key)
 if(plan.running){showModal(<ConfirmModal bAlertDialog strTitle="Гру запущено" strDescription="Закрийте її й спробуйте знову." strOKButtonText="Зрозуміло"/>);return}
 showModal(<UninstallModal plan={plan} after={after}/>)
}
function gameMenu(r,s,el,{toggleFav,open,after}){
 const g=s.games[r.key]
 showContextMenu(<Menu label={r.title}>
 <MenuItem onSelected={()=>open(r)}>Відкрити картку гри</MenuItem>
 <MenuItem onSelected={()=>toggleFav(r)}>{s.favorites?.[r.key]?"Прибрати з обраного":"Додати в обране"}</MenuItem>
 <MenuItem onSelected={()=>ext(gamePage(r.key))}>Сторінка гри ↗</MenuItem>
 {g&&<MenuItem tone="destructive" onSelected={()=>startUninstall(g,after).catch(e=>notify(e,true))}>Видалити гру…</MenuItem>}
 </Menu>,el||undefined)
}

// ---------- параметри запуску
const PRESETS=[["WINE_CPU_TOPOLOGY","2:0,1","Обмежити 2 ядрами (WINE_CPU_TOPOLOGY)","Для старих ігор, що зависають або прискорюються на багатоядерних CPU"],
 ["PROTON_USE_WINED3D","1","WineD3D замість DXVK (PROTON_USE_WINED3D)","Для DirectX 8/9, якщо гра чорна, зависає або вилітає"],
 ["PROTON_NO_ESYNC","1","Без esync (PROTON_NO_ESYNC)","Якщо гра зависає на завантаженні"],
 ["PROTON_NO_FSYNC","1","Без fsync (PROTON_NO_FSYNC)","Якщо гра зависає на завантаженні"]]
const envText=env=>Object.entries(env||{}).map(([k,v])=>k+"="+(/\s/.test(v)?JSON.stringify(v):v)).join(" ")
function LaunchParams({g,s}){
 const env=g.launch?.env||{}
 const [open,Open]=useState(false)
 const [on,On]=useState(()=>Object.fromEntries(PRESETS.map(([k,v])=>[k,env[k]===v])))
 const [custom,Custom]=useState(()=>envText(Object.fromEntries(Object.entries(env).filter(([k,v])=>!PRESETS.some(p=>p[0]===k&&p[1]===v)))))
 const [args,Args]=useState(g.launch?.args||"")
 const save=async(o=on,c=custom,a=args,quiet=false)=>{
 const text=[...PRESETS.filter(([k])=>o[k]).map(([k,v])=>k+"="+v),c.trim()].filter(Boolean).join(" ")
 try{await call("set_launch",g.key,text,a);if(!quiet)notify("Параметри запуску збережено")}catch(e){notify(e,true)}
 }
 const tools=[{data:"",label:"Як для всіх · "+(s.default||"не вибрано")},...s.tools.map(t=>({data:t,label:t}))]
 return <>
 <DialogButton className="action" onClick={()=>Open(!open)}><Icon name="gearS"/><span className="label">Параметри запуску</span>{open?"▴":"▾"}</DialogButton>
 {open&&<>
 <Picker label="Proton для цієї гри" value={g.version||""} options={tools} onChange={v=>call("choose",g.key,v).then(()=>notify("Proton: "+(v||"як для всіх"))).catch(e=>notify(e,true))}/>
 {PRESETS.map(([k,v,label,desc])=><ToggleField key={k} label={label} description={desc} checked={on[k]} onChange={x=>{const o={...on,[k]:x};On(o);save(o,custom,args,true)}}/>)}
 <TextField label="Власні змінні (KEY=VALUE через пробіл)" value={custom} onChange={e=>Custom(e.target.value)}/>
 <TextField label="Аргументи запуску гри" value={args} onChange={e=>Args(e.target.value)}/>
 <div className="row"><DialogButton className="action" onClick={()=>save()}>Зберегти</DialogButton>
 <DialogButton className="action" onClick={()=>{const o=Object.fromEntries(PRESETS.map(([k])=>[k,false]));On(o);Custom("");Args("");save(o,"","")}}>Скинути до типових</DialogButton></div>
 </>}</>
}

// ---------- картка гри
function Side({r,g,s}){
 const disk=g&&s.storage?.find(d=>d.data===(g.disk||"internal"))
 return <div className="side">{r.pic&&<img src={r.pic} alt=""/>}
 {[r.year,r.genre].filter(Boolean).length>0&&<p>{[r.year,r.genre].filter(Boolean).join(" · ")}</p>}
 {r.size&&<p>{r.size}</p>}
 {g&&<p><small>{disk?disk.label:"Носій відключено"}</small></p>}
 {g?.archive&&<p><small>{g.archive}</small></p>}
 </div>
}
function InstalledDetail({g,r,s,go,back,refresh}){
 const t=s.task&&s.task.key===g.key&&!s.task.finished?s.task:null
 const [dir,file]=split(g.exe)
 const after=()=>{refresh();back(true)}
 const install=async mode=>{
 try{
 let confirm=""
 if(g.source==="local"){
 const sha=(g.sha256_list||[""])[0]
 if(!await ask("Запустити інсталятор з локального архіву?","Файл: "+(g.archive||"?")+" · "+size(g.archive_size||0)+" · SHA-256: "+sha+". Інсталятор виконує код у префіксі Proton з доступом до ваших файлів — запускайте лише перевірені копії.","Запустити інсталятор"))return
 confirm=sha
 }
 const res=await call("install_game",g.key,mode,confirm)
 if(!res.manual){go(2);return}
 const id=await ensureShortcut(g,res)
 window.SteamClient.Apps.RunGame(((BigInt(id)<<32n)|0x2000000n).toString(),"",0,100)
 notify("Відкрито вікно інсталятора. Після закриття гру буде знайдено автоматично.")
 }catch(e){notify(e,true)}
 }
 return <Focusable className="actions" flow-children="column">
 <h2>{g.title}</h2>
 {t?<><DialogButton className="action primary" autoFocus onClick={()=>go(2)}>Перейти до завантаження</DialogButton><TaskCard t={t} s={s} compact onOpen={()=>go(2)}/></>:
 g.state==="broken"?<><p className="err">Попереднє видалення завершилося не повністю.</p><DialogButton className="action primary" autoFocus onClick={()=>startUninstall(g,after).catch(e=>notify(e,true))}><Icon name="retry"/>Повторити видалення</DialogButton></>:
 g.state==="needs_install"?<>
 <p className="note">Завантажено інсталятор, а не готову гру. OldGames запустить його {SILENT.includes(g.tech)?"у фоні й сам знайде гру":"у вікні; після встановлення гру буде знайдено автоматично"}.</p>
 <DialogButton className="action primary" autoFocus disabled={s.busy} onClick={()=>install(SILENT.includes(g.tech)?"auto":"manual")}><Icon name="gearS"/>Встановити гру</DialogButton>
 <small>Інсталятор виконується в префіксі Proton. Запускайте лише перевірені копії.</small>
 <p><small>Тип: {TECH[g.tech]||g.tech||"невідомо"} · {g.installer}</small></p>
 {SILENT.includes(g.tech)&&<DialogButton className="action" disabled={s.busy} onClick={()=>install("manual")}>Встановити вручну (вікно інсталятора)</DialogButton>}
 <DialogButton className="action" onClick={()=>call("detect",g.key).then(()=>{notify("Гру знайдено");refresh()}).catch(e=>notify(e,true))}>Знайти встановлену гру</DialogButton>
 </>:
 g.state==="needs_exe"||!g.exe?<>
 <p className="note">Не вдалося визначити файл запуску. Виберіть EXE гри.</p>
 <DialogButton className="action primary" autoFocus onClick={()=>chooseExe(g,refresh).catch(e=>notify(e,true))}>Вибрати файл гри…</DialogButton>
 </>:<>
 <DialogButton className="action primary" autoFocus onClick={()=>playGame(g).catch(e=>notify(e,true))}><Icon name="play"/>Грати</DialogButton>
 <DialogButton className="action" onClick={()=>chooseExe(g,refresh).catch(e=>notify(e,true))} onOKActionDescription="Змінити">
 <span className="two"><small>Файл запуску{g.candidates?.length>1?" · знайдено варіантів: "+g.candidates.length:""}</small><b>{file}</b><small>{dir||"корінь теки гри"}</small></span></DialogButton>
 </>}
 {g.state!=="broken"&&<LaunchParams g={g} s={s}/>}
 {g.state!=="broken"&&<FixesBlock g={g} s={s} refresh={refresh}/>}
 <DialogButton className="action" onClick={()=>ext(gamePage(g.key))}><Icon name="ext"/>Сторінка гри</DialogButton>
 <DialogButton className="action" onClick={()=>startUninstall(g,after).catch(e=>notify(e,true))}><span style={{color:"#ff8a73",display:"flex"}}><Icon name="trash"/></span>Видалити гру…</DialogButton>
 </Focusable>
}
const YES={true:"так",false:"ні",hackable:"з модом",limited:"обмежено","always on":"завжди",unknown:"невідомо","n/a":"—"}
const yes=v=>YES[(v||"").toLowerCase()]||v||"—"
function Pcgw({k}){
 const [d,D]=useState(null),[err,E]=useState("")
 useEffect(()=>{let ok=true;call("pcgw_info",k).then(x=>ok&&D(x)).catch(e=>ok&&E(String(e).replace(/^Error: /,"")));return ()=>{ok=false}},[k])
 if(err)return <small className="err">{err}</small>
 if(!d)return <small>PCGamingWiki: завантажую…</small>
 if(!d.found)return <small>На PCGamingWiki сторінку гри не знайдено.</small>
 const a=d.api,v=d.video
 const api=[a.direct3d&&"Direct3D "+a.direct3d,a.directdraw&&"DirectDraw "+a.directdraw,a.opengl&&"OpenGL "+a.opengl,a.glide&&"Glide "+a.glide,a.win64==="true"?"64-біт":a.win32==="true"?"32-біт":""].filter(Boolean).join(" · ")
 return <>
 {api&&<small>API: {api}</small>}
 <small>Широкий екран: {yes(v["widescreen resolution"])} · Ультраширокий: {yes(v.ultrawidescreen)}</small>
 <small>60 FPS: {yes(v["60 fps"])} · 120+ FPS: {yes(v["120 fps"])}{d.fps_notes?" — "+d.fps_notes:""}</small>
 <DialogButton className="action" onClick={()=>ext(d.url)}><Icon name="ext"/><span className="label">Сторінка PCGamingWiki</span></DialogButton>
 <small>{d.attribution}</small>
 </>
}
function FixesBlock({g,s,refresh}){
 const [d,D]=useState(null),[busy,B]=useState("")
 const load=()=>call("fixes",g.key).then(D).catch(e=>notify(e,true))
 useEffect(()=>{load()},[g.key,JSON.stringify(g.fixes||{})])
 const act=async(fn,id,msg)=>{B(id);try{await fn();notify(msg);await load();refresh()}catch(e){notify(e,true);await load()}finally{B("")}}
 const apply=f=>act(()=>call("apply_fix",g.key,f.id),f.id,"Фікс застосовано: "+f.name)
 const revert=async f=>{if(await ask("Скасувати фікс «"+f.name+"»?","Файли й налаштування буде повернено з резервної копії.","Скасувати фікс","Залишити"))act(()=>call("revert_fix",g.key,f.id),f.id,"Фікс скасовано: "+f.name)}
 return <>
 <h3>Фікси</h3>
 {!d?<small>Завантажую…</small>:<>
 {d.applied.map(f=><DialogButton key={f.id} className="action" disabled={busy===f.id} onClick={()=>f.status==="failed"?apply(f):revert(f)} onOKActionDescription={f.status==="failed"?"Повторити":"Скасувати фікс"}>
 <span className="two"><b>{(f.status==="failed"?"! ":"✓ ")+f.name}</b>
 <small className={f.status==="failed"?"err":""}>{f.status==="failed"?"Не вдалося: "+(f.error||"")+" · A — повторити":(f.auto?"Застосовано автоматично":"Застосовано")+(f.ts?" "+new Date(f.ts*1000).toLocaleDateString("uk-UA"):"")+" · A — скасувати фікс"}</small>
 {f.note&&f.status!=="failed"&&<small>{f.note}</small>}</span></DialogButton>)}
 {d.available.map(f=><DialogButton key={f.id} className="action" disabled={busy===f.id||!d.ready} onClick={()=>apply(f)} onOKActionDescription="Застосувати">
 <span className="two"><b>○ {f.name}</b><small>{f.desc}</small>{f.license&&<small>Ліцензія: {f.license}</small>}<small>{busy===f.id?"Застосовую…":d.ready?"A — застосувати":"Спершу встановіть гру"}</small></span></DialogButton>)}
 {d.info.map(i=><DialogButton key={i.url} className="action" onClick={()=>ext(i.url)}><span className="two"><b>↗ {i.name}</b>{i.desc&&<small>{i.desc}</small>}</span></DialogButton>)}
 {!d.applied.length&&!d.available.length&&!d.info.length&&<small>У базі OldGames фіксів для цієї гри немає.</small>}
 </>}
 <h3>Довідка PCGamingWiki</h3>
 <Pcgw k={g.key}/>
 </>
}
async function installerWarning(s){
 if(s.installer_ack)return true
 if(!await ask("Перше встановлення","Старі ігри часто постачаються з інсталяторами (Inno Setup, NSIS…). OldGames запускає їх у префіксі Proton — це виконання коду з архіву, який має доступ до ваших файлів. Встановлюйте лише копії з джерел, яким довіряєте.","Зрозуміло, продовжити"))return false
 await call("ack_installer").catch(()=>{})
 return true
}
function CatalogDetail({detail,s,go,refresh}){
 const win=detail.win||[],t=s.task&&!s.task.finished?s.task:null
 const places=s.storage||[]
 const [uid,Uid]=useState(win[0]?.[0]||""),[src,Src]=useState(""),[mirrors,M]=useState(null),[disk,Disk]=useState(()=>(places.find(x=>x.data===s.disk)||places[0])?.data)
 // 0.9.1: файли гри довантажуються після відкриття картки — вибір файлу оновлюємо, коли список з'явився/змінився
 useEffect(()=>{if(!win.some(w=>w[0]===uid))Uid(win[0]?.[0]||"")},[detail.key,win.map(w=>w[0]).join(",")])
 useEffect(()=>{let ok=true;M(null);if(uid)call("mirrors",uid).then(x=>ok&&M(x)).catch(()=>ok&&M([]));return ()=>{ok=false}},[uid])
 const dest=places.find(x=>x.data===disk)
 const install=async(file,preferred=src)=>{
 if(!dest){notify("Виберіть доступний носій",true);return}
 if(!await installerWarning(s))return
 call("install",detail.key,file?"":uid,file||"",preferred,dest.data).then(()=>{refresh();go(2)}).catch(e=>notify(e,true))
 }
 const cur=win.find(w=>w[0]===uid)
 const megaBig=cur&&cur[3]>(detail.mega_big||4.5*1024**3)&&(src===""||src==="MEGA")&&(mirrors||[]).some(([n])=>n==="MEGA")
 const importZip=async()=>{try{const data=await call("local_archives",detail.key);showModal(<ImportModal detail={detail} data={data} install={f=>install(f,"")}/>)}catch(e){notify(e,true)}}
 const srcs=[{data:"",label:"Авто"},...(mirrors||[]).map(([name])=>({data:name,label:name+(name==="MEGA"&&!s.mega?" (лише браузер)":""),disabled:name==="MEGA"&&!s.mega}))]
 const url=(mirrors||[]).find(([n])=>n===src)?.[1]
 return <Focusable className="actions" flow-children="column">
 <h2>{detail.title}</h2>
 {detail.loading?<small>Перевіряю файли гри…</small>:t?<>
 <DialogButton className="action primary" autoFocus onClick={()=>go(2)}>Перейти до завантаження</DialogButton>
 {t.key!==detail.key&&<small>Зараз встановлюється «{t.title}». Нове завантаження — після завершення.</small>}
 </>:win.length?<>
 <DialogButton className="action primary" autoFocus onClick={()=>install("")}><Icon name="down"/>Завантажити й встановити</DialogButton>
 {win.length>1&&<Picker label="Файл" value={uid} options={win.map(([id,x,sz])=>({data:id,label:x+(sz?" · "+sz:"")}))} onChange={Uid}/>}
 <Picker label="Куди встановити" value={disk} options={places.map(x=>({data:x.data,label:x.label}))} onChange={Disk}/>
 {dest?.free<5*1024**3&&<small className="err">Мало місця: потрібен простір для архіву, гри та Proton.</small>}
 <Picker label="Джерело" value={src} options={srcs} onChange={Src}/>
 {win.length===1&&<small>{win[0][1]}{win[0][2]?" · "+win[0][2]:""}</small>}
 {megaBig&&<small className="err">Файл більший за 4,5 ГБ: MEGA обмежує анонімне завантаження ~5 ГБ за кілька годин — скачування може йти в кілька заходів (OldGames продовжить сам).</small>}
 </>:<>
 <DialogButton className="action primary" autoFocus onClick={()=>ext(gamePage(detail.key))}><Icon name="ext"/>Відкрити в браузері</DialogButton>
 <small>Файлу, який OldGames може встановити сам, немає — доступне завантаження через браузер.</small>
 </>}
 <DialogButton className="action" onClick={()=>ext(gamePage(detail.key))}><Icon name="ext"/>Сторінка гри</DialogButton>
 {url&&<DialogButton className="action" onClick={()=>ext(url)}><Icon name="ext"/>{src} у браузері</DialogButton>}
 {(detail.other||[]).map(([id,x])=><DialogButton key={id} className="action" onClick={()=>ext("https://oldgamesdownload.com/file/"+id+"/")}><Icon name="ext"/><span className="label">{x}</span></DialogButton>)}
 {(detail.docs||[]).map(([url,x])=><DialogButton key={url} className="action" onClick={()=>ext(url)}><Icon name="ext"/><span className="label">{x}</span></DialogButton>)}
 {!t&&<DialogButton className="action" onClick={importZip}>Імпорт з файлу…</DialogButton>}
 <small>Встановлюйте лише дозволені копії з джерел, яким довіряєте.</small>
 </Focusable>
}

// ---------- галерея
const Tile=React.memo(function Tile({r,selected,auto,badge,onFocusKey,onOpen,onMenu}){
 return <DialogButton className={"tile"+(selected?" selected":"")} preferredFocus={selected} autoFocus={auto} title={r.title}
 onFocus={()=>onFocusKey(r.key)} onClick={()=>onOpen(r.key)} onMenuButton={e=>{e.stopPropagation();onMenu(r.key,e.currentTarget||e.target)}}
 onOKActionDescription="Відкрити" onMenuActionDescription="Меню гри">
 <img src={r.pic} alt={r.title} loading="lazy"/>{badge&&<mark>{badge}</mark>}</DialogButton>
})

function App(){
 const [s,S]=useState(lastState||{games:{},tools:[],local:[],storage:[],favorites:{}})
 const [tab,setTab]=useState(mem.tab)
 const [q,Q]=useState(mem.tab===0?mem.term:"")
 const [rows,R]=useState(mem.rows),[n,N]=useState(mem.n),[more,More]=useState(mem.more),[term,Term]=useState(mem.term),[order,Order]=useState(mem.order)
 const [genre,Genre]=useState(mem.genre),[only,Only]=useState(mem.only),[errors,Errors]=useState(mem.errors)
 const [busy,Busy]=useState(false),[fail,Fail]=useState("")
 const [detail,D]=useState(null)
 const [focusKey,setFocusKey]=useState(mem.focus[mem.tab]||"")
 const [autoKey,setAutoKey]=useState(mem.focus[mem.tab]||"*")
 const [art,Art]=useState({})
 const tabRef=useRef(null),searchWrap=useRef(null),sortRef=useRef(null),filterRef=useRef(null),inFlight=useRef(false),seq=useRef(0),moreFocused=useRef(false)
 const mine=tab===1,fav=tab===4,downloads=tab===2,settings=tab===3,main=tab===0
 const browse=(main||mine||fav)&&!detail
 Object.assign(mem,{tab,rows,n,more,term,order,genre,only,errors})

 const refresh=useCallback(async()=>{const st=await call("state");lastState=st;S(st)},[])
 useEffect(()=>{
 refresh().catch(()=>{})
 if(!mem.loaded)search(1,mem.term,mem.order)
 const onTask=t=>S(p=>({...p,task:t,busy:!t.finished}))
 const onState=()=>refresh().catch(()=>{})
 // каталог довантажився у фоні (після перезавантаження консолі мережі могло не бути)
 const onCatalog=()=>{const l=live.current;if(l.main&&!l.rows.length&&!l.busy)l.search(1,l.term,l.order)}
 addEventListener("og_task",onTask);addEventListener("og_state",onState);addEventListener("og_catalog",onCatalog)
 const id=setInterval(onState,10000) // запасний варіант; основне — події og_task/og_state
 return ()=>{clearInterval(id);removeEventListener("og_task",onTask);removeEventListener("og_state",onState);removeEventListener("og_catalog",onCatalog)}
 },[])

 async function search(i,query=q.trim(),sorting=order){
 if(i>1&&inFlight.current)return
 inFlight.current=true
 const token=++seq.current
 Busy(true);Fail("")
 if(i===1){Term(query);More(false);Errors(0);setFocusKey("")}
 try{
 const res=await call("search",query,i,sorting)
 if(token!==seq.current)return
 R(prev=>Array.from(new Map([...(i===1?[]:prev),...res.rows].map(x=>[x.key,x])).values()))
 N(i);More(res.more);Errors(res.errors);mem.loaded=true
 // 0.10.1: курсор стояв на «Ще →» — нові плитки вставляються ПЕРЕД нею, і фокус «їхав» у кінець списку.
 // Ставимо фокус на першу нову гру (нова плитка монтується з autoFocus)
 if(i>1&&moreFocused.current){const k=(res.rows||[]).find(x=>!live.current.items.some(y=>y.key===x.key))?.key;if(k){setFocusKey(k);setAutoKey(k);mem.focus[mem.tab]=k}}
 }catch(e){if(token===seq.current)Fail(String(e).replace(/^Error: /,""))}
 finally{if(token===seq.current){Busy(false);inFlight.current=false}}
 }
 // пошук у каталозі — автоматично через 600 мс після введення
 useEffect(()=>{if(!main||q.trim()===term)return;const id=setTimeout(()=>search(1,q.trim()),600);return ()=>clearTimeout(id)},[q,main])

 function go(i){
 D(null);setTab(i);Q(i===0?mem.term:"");Genre("");Only(false)
 const k=mem.focus[i]||"";setFocusKey(k);setAutoKey(k||"*")
 }
 const prevNext=d=>go(ORDER_TABS[(ORDER_TABS.indexOf(tab)+d+5)%5])
 const toggleFav=r=>call("favorite",r.key).then(refresh).catch(e=>notify(e,true))
 async function openDetail(r){
 if(s.games[r.key]){D({...r});return}
 D({...r,loading:true})
 try{const o=await call("options",r.key);D(d=>d&&d.key===r.key?{...r,...o}:d)}catch(e){notify(e,true);D(d=>d&&d.key===r.key?{...r,win:[],other:[]}:d)}
 }
 const closeDetail=(removed=false)=>{const k=detail?.key;D(null);setAutoKey(removed?"*":k||"*");if(removed)setFocusKey("")}
 const focusTab=()=>tabRef.current?.focus?.()

 const list=mine?Object.values(s.games):fav?Object.values(s.favorites||{}):rows
 const byKey=useMemo(()=>new Map(rows.map(r=>[r.key,r])),[rows])
 const all=(mine||fav?list.map(r=>({...byKey.get(r.key),...r})):list).filter(r=>main||!q.trim()||r.title.toLowerCase().includes(q.trim().toLowerCase()))
 const items=all.filter(r=>(!only||r.zip||s.games[r.key])&&(!genre||genre===r.genre))
 const current=items.find(r=>r.key===focusKey)||items[0]
 const onFocusKey=useCallback(k=>{setFocusKey(k);setAutoKey(a=>a===k||a==="*"?"":a);mem.focus[mem.tab]=k},[])
 // стабільні колбеки для React.memo(Tile): події прогресу не перемальовують усю стрічку
 const live=useRef({});live.current={items,s,openDetail,main,rows,busy,term,order,search}
 const onOpen=useCallback(k=>{const {items,openDetail}=live.current,r=items.find(x=>x.key===k);if(r)openDetail(r)},[])
 const onMenu=useCallback((k,el)=>{const {items,s,openDetail}=live.current,r=items.find(x=>x.key===k);if(r)gameMenu(r,s,el,{toggleFav,open:openDetail,after:()=>{refresh();setAutoKey("*")}})},[])
 useEffect(()=>{if(!main||!more||busy||!current)return;const i=items.indexOf(current);if(i>=items.length-2)search(n+1,term)},[current?.key,main,more,busy])
 useEffect(()=>{
 let ok=true
 const id=setTimeout(async()=>{if(!current||detail||!browse)return;try{const a=await call("art",current.key);if(ok)Art({...a,key:current.key})}catch{}},650)
 return ()=>{ok=false;clearTimeout(id)}
 },[current?.key,detail?.key,tab])
 const visual=art.key===current?.key?art:{}

 const openFilters=()=>showModal(<FilterModal all={all} catalog={main} init={{only,genre}} apply={(o,g)=>{Only(o);Genre(g)}}/>,filterRef.current||undefined)
 const openSort=()=>showContextMenu(<Menu label="Порядок у каталозі">{Object.entries(RANKS).map(([v,l])=><MenuItem key={v} onSelected={()=>{Order(v);Q("");Genre("");search(1,"",v)}}>{(v===order?"✓ ":"")+l}</MenuItem>)}</Menu>,sortRef.current||undefined)
 const findFocus=()=>searchWrap.current?.querySelector("input")?.focus()
 const badge=r=>{const g=s.games[r.key];if(s.task&&!s.task.finished&&s.task.key===r.key)return s.task.percent+"%";if(g)return g.state==="needs_install"?"⚙":g.state==="broken"?"!":"✓";return s.favorites?.[r.key]?"♥":""}
 const cta=r=>{
 const g=s.games[r.key]
 if(s.task&&!s.task.finished&&s.task.key===r.key)return ["Перейти до завантаження","down",()=>go(2)]
 if(g?.state==="ready"&&g.exe)return ["Грати","play",()=>playGame(g).catch(e=>notify(e,true))]
 if(g?.state==="needs_install")return ["Встановити гру","gearS",()=>openDetail(r)]
 if(g?.state==="broken")return ["Повторити видалення","retry",()=>openDetail(r)]
 if(g)return ["Відкрити гру","play",()=>openDetail(r)]
 return r.zip?["Завантажити й встановити","down",()=>openDetail(r)]:["Відкрити в браузері","ext",()=>openDetail(r)]
 }
 const metaLine=r=>{const g=s.games[r.key];return [r.year,r.genre,r.size,g?(g.state==="needs_install"?"Потрібне встановлення":g.state==="ready"?"Встановлено":""):!r.zip?"Лише браузер":"Готова до встановлення"].filter(Boolean).join(" · ")}

 const sidebar=<Focusable className="nav" flow-children="column" navEntryPreferPosition={PREFERRED_CHILD}>
 <Brand/>
 {ORDER_TABS.map(i=><Tab key={i} i={i} active={tab===i} go={go} tabRef={tabRef} badge={i===1?Object.keys(s.games).length:i===2&&s.busy?1:0}/>)}
 <MiniStatus t={s.task}/>
 </Focusable>

 const toolbar=<Focusable className="row" flow-children="row">
 <div className="searchbox" ref={searchWrap}><TextField placeholder={main?"Знайти гру в каталозі":"Фільтр за назвою"} value={q} bShowClearAction onChange={e=>Q(e.target.value)} onKeyDown={e=>{if(e.key==="Enter"&&main)search(1)}}/></div>
 <DialogButton ref={filterRef} className="action" onClick={openFilters}><Icon name="filter"/>{only||genre?"Фільтри •":"Фільтри"}</DialogButton>
 {main&&<DialogButton ref={sortRef} className="action" onClick={openSort}><Icon name="sort"/>{term?"Сортування":RANKS[order]}</DialogButton>}
 </Focusable>

 let screen
 if(detail){
 const g=s.games[detail.key]
 screen=<><div className="crumb">{SECTIONS[tab]} › {detail.title}</div>
 <Focusable className="detail" flow-children="row" key={detail.key}><Side r={detail} g={g} s={s}/>
 {g?<InstalledDetail g={{...detail,...g}} r={detail} s={s} go={go} back={closeDetail} refresh={refresh}/>:<CatalogDetail detail={detail} s={s} go={go} refresh={refresh}/>}</Focusable></>
 }else if(downloads){
 screen=<Focusable className="scroll" flow-children="column"><h2>Завантаження</h2>
 {s.task?<TaskCard t={s.task} s={s} autoFocus onOpen={()=>openDetail({key:s.task.key,title:s.task.title,...(s.games[s.task.key]||byKey.get(s.task.key)||{})})}/>:
 <div className="empty"><p>Завантажень немає</p><DialogButton className="action primary" autoFocus onClick={()=>go(0)}>До каталогу</DialogButton></div>}
 </Focusable>
 }else if(settings){
 const tools=s.tools.map(t=>({data:t,label:t})),places=s.storage||[]
 screen=<Focusable className="scroll" flow-children="column"><h2>Налаштування</h2>
 {tools.length?<Picker autoFocus label="Proton для всіх ігор" value={s.default} options={tools} onChange={v=>call("choose","",v).then(refresh).catch(e=>notify(e,true))}/>:
 <DialogButton className="action" autoFocus onClick={()=>notify("Встановіть Proton у Steam: Налаштування → Сумісність",true)}>Proton не знайдено</DialogButton>}
 <small>Поширюється на всі ігри, для яких вибрано «Як для всіх».</small>
 <Picker label="Носій за замовчуванням" value={s.disk||places[0]?.data} options={places.map(x=>({data:x.data,label:x.label}))} onChange={v=>call("set_disk",v).then(refresh).catch(e=>notify(e,true))}/>
 <h3>Сховища</h3>
 {places.map(x=><Field key={x.data} focusable label={x.data==="internal"?"Внутрішній SSD":x.data.split("/").pop()} description={x.path}>{size(x.free)} вільно</Field>)}
 <Field focusable label="Автофікси (PCGamingWiki)" description="З'являться в наступній версії">скоро</Field>
 <h3>Про плагін</h3>
 <UpdateRow s={s}/>
 <Field focusable label="Дані плагіна" description="~/Games/OldGames">OldGames {s.version||""}</Field>
 </Focusable>
 }else if(!current){
 const action=busy&&main?null:(fail||!rows.length)&&main?["Спробувати знову",()=>search(1,term)]:(only||genre)?["Скинути фільтри",()=>{Only(false);Genre("")}]:q.trim()&&main?["Скинути пошук",()=>{Q("");search(1,"")}]:!main?["До каталогу",()=>go(0)]:null
 screen=<>{toolbar}{busy&&main?<><div className="hero skeleton"/><div className="shelf"><div className="heading"><strong>Завантажую каталог…</strong></div><div className="strip">{[0,1,2,3,4].map(i=><div key={i} className="skel"/>)}</div></div></>:
 <div className="empty"><p className={fail?"err":""}>{fail&&main?fail:q.trim()?"Нічого не знайдено за «"+q.trim()+"»":mine?"Тут з’являться встановлені ігри":fav?"Натисніть ♥ на грі в каталозі":"Ігор не знайдено"}</p>
 {action&&<DialogButton className="action primary" autoFocus onClick={action[1]}>{action[0]}</DialogButton>}</div>}</>
 }else{
 const [label,icon,act]=cta(current)
 const idx=items.indexOf(current)
 screen=<>{toolbar}
 <div className="hero">
 <img key={current.key} className="scene" src={visual.hero||current.hero||current.pic} alt="" onError={e=>{if(e.currentTarget.src!==current.pic)e.currentTarget.src=current.pic}}/>
 <div className="copy">
 <div className="logoBox">{visual.logo?<img className="gameLogo" src={visual.logo} alt={current.title} onError={()=>Art({})}/>:<h1 title={current.title}>{current.title}</h1>}</div>
 <div className="meta" title={metaLine(current)}>{metaLine(current)||"Windows"}</div>
 <Focusable className="row" flow-children="row" navEntryPreferPosition={PREFERRED_CHILD}>
 <DialogButton className="action primary" preferredFocus onClick={act}><Icon name={icon}/>{label}</DialogButton>
 <DialogButton className="action fav" aria-label="Обране" onClick={()=>toggleFav(current)} style={{color:s.favorites?.[current.key]?"#ffb32e":undefined}}><Icon name="heart" fill={!!s.favorites?.[current.key]}/></DialogButton>
 <DialogButton className="action fav" aria-label="Меню гри" onClick={e=>gameMenu(current,s,e?.currentTarget,{toggleFav,open:openDetail,after:()=>{refresh();setAutoKey("*")}})}><Icon name="dots"/></DialogButton>
 </Focusable></div></div>
 <div className="shelf"><div className="heading"><strong>{mine?"Встановлені ігри":fav?"Обране":term?"Результати пошуку":order==="popular"?"Популярні ігри":RANKS[order]}</strong>
 <small className={fail?"err":""}>{fail||((idx+1)+" / "+items.length+(main&&more?" · ще є":"")+(errors>0?" · не відповіли: "+errors:"")+(busy?" · завантаження…":""))}</small></div>
 <Focusable className="strip" flow-children="row" key={tab} navEntryPreferPosition={PREFERRED_CHILD}>
 {items.map((r,i)=><Tile key={r.key} r={r} selected={current.key===r.key} auto={autoKey===r.key||(autoKey==="*"&&r===current)} badge={badge(r)} onFocusKey={onFocusKey} onOpen={onOpen} onMenu={onMenu}/>)}
 {main&&more&&<DialogButton className="tile" onFocus={()=>{moreFocused.current=true;if(!busy)search(n+1,term)}} onBlur={()=>{moreFocused.current=false}} onClick={()=>search(n+1,term)}><span className="more">{busy?"…":"Ще →"}</span></DialogButton>}
 </Focusable></div></>
 }

 return <Focusable className="og" flow-children="row"
 onButtonDown={e=>{const {button,is_repeat}=e.detail||{};if(is_repeat)return;if(button===5||button===6){e.stopPropagation();prevNext(button===5?-1:1)}}}>
 <style>{css}</style>
 {sidebar}
 <Focusable className="stage" flow-children="column"
 onCancelButton={e=>{e.stopPropagation();if(detail)closeDetail();else focusTab()}} onCancelActionDescription={detail?"Назад":"До розділів"}
 onSecondaryButton={browse?e=>{e.stopPropagation();openFilters()}:undefined} onSecondaryActionDescription={browse?"Фільтри":undefined}
 onOptionsButton={browse?e=>{e.stopPropagation();findFocus()}:undefined} onOptionsActionDescription={browse?"Пошук":undefined}>
 {screen}
 </Focusable>
 </Focusable>
}

// ---------- QAM-панель
function Quick(){
 const [s,S]=useState(lastState),[upd,Upd]=useState("")
 useEffect(()=>{
 let ok=true
 call("state").then(x=>{lastState=x;if(ok)S(x)}).catch(()=>{})
 const f=t=>S(p=>p&&({...p,task:t,busy:!t.finished}))
 addEventListener("og_task",f)
 return ()=>{ok=false;removeEventListener("og_task",f)}
 },[])
 const t=s?.task
 const last=s&&Object.values(s.games).filter(g=>g.state==="ready"&&g.exe).sort((a,b)=>(b.played||0)-(a.played||0))[0]
 const open=()=>{Navigation.CloseSideMenus();Navigation.Navigate(route)}
 return <PanelSection><style>{css}</style>
 <PanelSectionRow><ButtonItem layout="below" onClick={open}>Відкрити OldGames</ButtonItem></PanelSectionRow>
 <PanelSectionRow><ButtonItem layout="below" disabled={!!(t&&!t.finished)} description={upd||(t&&!t.finished?"Оновлення — після завершення завантаження":"Версія "+(s?.version||""))} onClick={()=>updatePlugin(s,Upd)}>Перевірити оновлення</ButtonItem></PanelSectionRow>
 {t&&<PanelSectionRow><ProgressBarWithInfo label={t.title} nProgress={t.percent} sOperationText={(t.error?"Помилка":t.finished?"Готово":t.stage_name)+" · "+t.percent+" %"}/></PanelSectionRow>}
 {t&&!t.finished&&<PanelSectionRow><ButtonItem layout="below" onClick={()=>cancelTask(t).catch(e=>notify(e,true))}>Скасувати</ButtonItem></PanelSectionRow>}
 {last&&<PanelSectionRow><ButtonItem layout="below" description={last.title} onClick={()=>{Navigation.CloseSideMenus();playGame(last).catch(e=>notify(e,true))}}>▶ Грати</ButtonItem></PanelSectionRow>}
 </PanelSection>
}
let games=[],alive=true,pending=null,again=false
const ART_REVISION=2
const clean=t=>t.replace(/_/g," ").replace(/\s*\[(?:Windows|PC|RIP|ISO|EN)\]$/i,"").replace(/\s+/g," ").trim()
function bitmap(b){
 return new Promise((ok,no)=>{const img=new Image();img.onload=()=>ok(img);img.onerror=no;img.src="data:image/"+(b.startsWith("AAAB")?"x-icon":b.startsWith("UklG")?"webp":b.startsWith("iVB")?"png":"jpeg")+";base64,"+b})
}
function makeArt(images,name,type){
 const [w,h]=[[600,900],[1920,620],[1000,310],[920,430],[256,256]][type]
 const c=document.createElement("canvas");c.width=w;c.height=h
 const x=c.getContext("2d")
 const fit=(img,boxW,boxH,cover=false,dx=0,dy=0)=>{
 const ratio=(cover?Math.max:Math.min)(boxW/img.width,boxH/img.height)
 const a=img.width*ratio,b=img.height*ratio
 x.drawImage(img,dx+(boxW-a)/2,dy+(boxH-b)/2,a,b)
 }
 if(type!==2){
 const im=type===1?images[1]:type===3?images[2]||images[1]:images[0]
 x.fillStyle="#101725";x.fillRect(0,0,w,h)
 if(type===0||!im){x.filter="blur(22px)";fit(images[0],w,h,true);x.filter="none";fit(images[0],w,h)}
 else fit(im,w,h,true)
 if(type===1||type===3){
 const g=x.createLinearGradient(0,0,w,0);g.addColorStop(0,"#081021e8");g.addColorStop(.64,"#08102122");g.addColorStop(1,"#08102100");x.fillStyle=g;x.fillRect(0,0,w,h)
 }
 }
 if(type===2||type===3){
 const words=name.split(" ");let a="",b=""
 for(const word of words){if(a.length<name.length*.45)a+=(a?" ":"")+word;else b+=(b?" ":"")+word}
 x.font="italic 900 "+(type===2?115:62)+"px Arial";x.lineJoin="round";x.lineWidth=type===2?14:7;x.strokeStyle="#091529";x.textBaseline="middle"
 for(const [i,t] of [a,b].entries()){if(!t)continue
 const args=[t,32,h/2+(b?(i-.5)*(type===2?124:72):0),type===2?925:530]
 x.fillStyle=i?"#ffcd49":"white";x.strokeText(...args);x.fillText(...args)}
 }
 return c.toDataURL("image/png").split(",")[1]
}
// AppID з бібліотеки використовуємо лише якщо це справді ярлик OldGames (тип «не зі Steam» і shortcuts.vdf не заперечує)
function foreignAppid(g,info,id){
 const o=window.appStore?.GetAppOverviewByAppID?.(id)
 if(!o||o.app_type!==1073741824)return true
 return info.owned===false&&o.display_name!==clean(g.title)
}
async function ensureShortcut(g,info){
 let id=info.appid
 const apps=window.SteamClient.Apps
 if(id&&foreignAppid(g,info,id)){
 console.warn("OldGames: AppID",id,"не є ярликом OldGames цієї гри — створюю новий ярлик")
 await call("shortcut_reset",g.key)
 id=0
 }
 if(!id){
 id=await apps.AddShortcut(clean(g.title),info.path,info.dir,"")
 if(!id)throw Error("Steam не створив ярлик")
 await call("shortcut",g.key,id)
 await new Promise(r=>setTimeout(r,700))
 }
 apps.SetShortcutName(id,clean(g.title))
 return id
}
function ogCollection(id){
 const cs=window.collectionStore
 if(!cs?.GetCollection)return null
 return (id&&cs.GetCollection(id))||(cs.GetUserCollectionsByName?.("OldGames")||[])[0]||null
}
// Справжня колекція Steam «OldGames» замість патча вкладки бібліотеки
async function syncCollection(st){
 const cs=window.collectionStore,as=window.appStore
 if(!cs?.NewUnsavedCollection||!as?.GetAppOverviewByAppID)return
 const ids=Object.values(st.games).map(g=>g.appid).filter(Boolean)
 let c=ogCollection(st.collection)
 if(!c){if(!ids.length)return;c=cs.NewUnsavedCollection("OldGames",undefined,[]);await c.Save()}
 if(c.id&&c.id!==st.collection)await call("collection",c.id)
 const have=new Set(c.allApps.map(a=>a.appid))
 const add=ids.filter(id=>!have.has(id)).map(id=>as.GetAppOverviewByAppID(id)).filter(Boolean)
 if(add.length){c.AsDragDropCollection().AddApps(add);await c.Save()}
}
async function removeFromSteam(appid){
 if(!appid)return
 const apps=window.SteamClient.Apps
 try{
 const c=ogCollection((await call("state")).collection),o=window.appStore?.GetAppOverviewByAppID(appid)
 if(c&&o&&c.allApps.some(a=>a.appid===appid)){c.AsDragDropCollection().RemoveApps([o]);await c.Save()}
 }catch(e){console.error("OldGames collection",String(e))}
 for(const t of [0,1,2,3,4])try{await apps.ClearCustomArtworkForApp(appid,t)}catch{}
 try{await apps.ClearCustomLogoPositionForApp(appid)}catch{}
 try{apps.RemoveShortcut(appid)}catch(e){console.error("OldGames RemoveShortcut",String(e))}
}
async function syncOnce(){
 const st=await call("state")
 games=Object.values(st.games)
 for(const g of games){
 if(!alive)return
 if(g.appid&&g.artwork===g.appid&&g.artRevision===ART_REVISION)continue
 if(!g.appid&&g.state!=="ready")continue
 try{
 // завжди через ensureShortcut: оформлення лише для підтвердженого ярлика OldGames
 const info=await call("shortcut_info",g.key)
 const prev=g.appid
 g.appid=await ensureShortcut(g,info)
 if(prev!==g.appid)g.artwork=0
 const apps=window.SteamClient.Apps
 apps.SetShortcutName(g.appid,clean(g.title))
 const links=await call("art",g.key)
 const getPic=async u=>u?bitmap(await call("image",u)):null
 const cover=await getPic(links.cover)
 const pics=[cover]
 if(g.artwork!==g.appid)await apps.SetCustomArtworkForApp(g.appid,makeArt(pics,g.title,0),"png",0)
 for(const [type,tag] of [[1,"hero"],[2,"logo"],[3,"banner"]]){
 let data
 if(links[tag]){
 const img=await getPic(links[tag])
 const canvas=document.createElement("canvas")
 const ratio=Math.min(1,(type===2?1200:1920)/img.width)
 canvas.width=Math.round(img.width*ratio);canvas.height=Math.round(img.height*ratio)
 canvas.getContext("2d").drawImage(img,0,0,canvas.width,canvas.height)
 data=canvas.toDataURL("image/png").split(",")[1]
 }else data=makeArt(pics,g.title,type)
 await apps.SetCustomArtworkForApp(g.appid,data,"png",type)
 }
 const ico=await call("gameicon",g.key)
 const original=ico?await bitmap(ico).catch(()=>null):null
 const icon=await call("decorated",g.key,g.appid,makeArt([original||cover],g.title,4))
 apps.SetShortcutIcon(g.appid,icon)
 await call("applied",g.key,g.appid)
 console.info("OldGames artwork ready",g.appid)
 }catch(e){console.error("OldGames artwork",String(e))}
 }
 if(alive)await syncCollection({...st,games:Object.fromEntries(games.map(g=>[g.key,g]))}).catch(e=>console.error("OldGames collection",String(e)))
}
// Синхронізація лише за потреби (старт, запуск, етап steam задачі); паралельні виклики об'єднуються
function sync(){
 if(pending){again=true;return pending}
 pending=(async()=>{do{again=false;await syncOnce()}while(again&&alive)})().finally(()=>{pending=null})
 return pending
}
const handled=new Set()
async function onTask(t){
 if(!t||t.stage!=="steam"||t.finished||handled.has(t.id))return
 handled.add(t.id)
 try{await sync()}catch(e){console.error("OldGames sync",String(e))}
 finally{await call("steam_done",t.id).catch(()=>{})}
}

export default definePlugin(()=>{
 alive=true
 // 0.9.1: стилі рендеряться всередині App (вікно Big Picture) і Quick (вікно QAM): document.head тут
 // належить SharedJSContext, тож CSS звідти НЕ діяв на екран плагіна (усе «наближене», без стилів)
 routerHook.addRoute(route,App)
 addEventListener("og_task",onTask)
 sync().catch(console.error)
 return {name:"OldGames",titleView:<div>OldGames</div>,content:<Quick/>,icon:<span>OG</span>,onDismount:()=>{alive=false;removeEventListener("og_task",onTask);routerHook.removeRoute(route)}}
})
