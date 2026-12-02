import {useState} from 'react';
type Entity={id:string;name:string;aliases?:string[];code?:string;year?:number|null;major?:string|null};
export type AnnotationContext={id:string;calendar:{days:string[];start_hour:number;end_hour:number};instructors:Entity[];rooms:Entity[];groups:Entity[];activities:Entity[];[key:string]:unknown};
const byLabel=(a:Entity,b:Entity)=>(a.name||a.code||'').localeCompare(b.name||b.code||'',undefined,{numeric:true,sensitivity:'base'});
const label=(e:Entity)=>`${e.name}${e.code&&e.code!==e.name?` (${e.code})`:''}${e.aliases?.length?` / ${e.aliases.join(' / ')}`:''}`;
/** The target of a rule. Lists are sorted; student groups are narrowed step by step: year, then major, then group. */
export function TargetPicker({entities,value,onChange,disabled,ar,index,groups,title}:{entities:Entity[];value:string;onChange:(id:string)=>void;disabled:boolean;ar:boolean;index:number;groups:boolean;title?:string}){
 const chosen=entities.find(e=>e.id===value);
 const [year,setYear]=useState<string>(chosen?.year!=null?String(chosen.year):''),[major,setMajor]=useState<string>(chosen?.major||'');
 const cascade=groups&&entities.some(e=>e.year!=null||e.major);
 const years=[...new Set(entities.map(e=>e.year).filter((y):y is number=>y!=null))].sort((a,b)=>a-b);
 const inYear=entities.filter(e=>!year||String(e.year)===year);
 const majors=[...new Set(inYear.map(e=>e.major).filter((m):m is string=>!!m))].sort((a,b)=>a.localeCompare(b));
 const shown=(cascade?inYear.filter(e=>!major||e.major===major):entities).slice().sort(byLabel);
 const pick=<select aria-label={`Rule target ${index+1}`} value={shown.some(e=>e.id===value)?value:''} disabled={disabled} onChange={e=>onChange(e.target.value)}><option value="">{ar?'اختر…':'Choose…'}{cascade?` (${shown.length})`:''}</option>{shown.map(e=><option key={e.id} value={e.id}>{label(e)}</option>)}</select>;
 if(!cascade)return <label>{title??(ar?'الكيان':'Target')}{pick}</label>;
 return <div className="target-cascade"><label>{ar?'السنة':'Year'}<select aria-label={`Rule target year ${index+1}`} value={year} disabled={disabled} onChange={e=>{setYear(e.target.value);setMajor('');onChange('');}}><option value="">{ar?'كل السنوات':'All years'}</option>{years.map(y=><option key={y} value={y}>{ar?`السنة ${y}`:`Year ${y}`}</option>)}</select></label>
 <label>{ar?'التخصص':'Major'}<select aria-label={`Rule target major ${index+1}`} value={major} disabled={disabled} onChange={e=>{setMajor(e.target.value);onChange('');}}><option value="">{ar?'كل التخصصات':'All majors'}</option>{majors.map(m=><option key={m} value={m}>{m}</option>)}</select></label>
 <label>{ar?'المجموعة':'Group'}{pick}</label></div>;
}
export type RuleDraft={type:string;target:string;day:string;start:string;end:string};
const targets:Record<string,{field:string;collection:'instructors'|'rooms'|'groups'|'activities';en:string;ar:string}>={unavailable:{field:'instructor_id',collection:'instructors',en:'Instructor unavailable',ar:'مدرس غير متاح'},preferred_period:{field:'instructor_id',collection:'instructors',en:'Instructor preferred time',ar:'وقت مفضل للمدرس'},room_unavailable:{field:'room_id',collection:'rooms',en:'Room unavailable',ar:'قاعة غير متاحة'},group_unavailable:{field:'group_id',collection:'groups',en:'Group unavailable',ar:'مجموعة غير متاحة'},activity_allowed:{field:'activity_id',collection:'activities',en:'Activity permitted window',ar:'فترة مسموحة للنشاط'},group_allowed:{field:'group_id',collection:'groups',en:'Group permitted window',ar:'فترة مسموحة للمجموعة'}};
/** step: 1 = whole hours (the evaluation guide), 0.5 = half hours (scheduling rules). */
export function annotationRule(draft:RuleDraft,context:AnnotationContext,step=1){
 const spec=targets[draft.type];const start=Number(draft.start),end=Number(draft.end);
 if(!spec||!context[spec.collection].some(e=>e.id===draft.target)||!context.calendar.days.includes(draft.day)||draft.start===''||draft.end===''||!Number.isInteger(start/step)||!Number.isInteger(end/step)||start<context.calendar.start_hour||end>context.calendar.end_hour||start>=end)return null;
 return {kind:'rule',data:{type:draft.type,[spec.field]:draft.target,day:draft.day,start_hour:start,end_hour:end,strength:draft.type==='preferred_period'?'preferred':'mandatory'}};
}
export function AnnotationRuleEditor({draft,context,index,lang,disabled,onChange,onRemove,step=1}:{draft:RuleDraft;context:AnnotationContext;index:number;lang:'en'|'ar';disabled:boolean;onChange:(r:RuleDraft)=>void;onRemove:()=>void;step?:number}){
 const ar=lang==='ar',spec=targets[draft.type];const entities=spec?context[spec.collection]:[];
 const hours=Array.from({length:Math.round((context.calendar.end_hour-context.calendar.start_hour)/step)+1},(_,i)=>context.calendar.start_hour+i*step);
 const clock=(h:number)=>`${String(Math.floor(h)).padStart(2,'0')}:${h%1?'30':'00'}`;
 return <fieldset className="annotation-rule" disabled={disabled}><legend>{ar?'القيد':'Rule'} {index+1}</legend><div className="exam-settings"><label>{ar?'نوع القيد':'Rule type'}<select aria-label={`Rule type ${index+1}`} value={draft.type} onChange={e=>onChange({...draft,type:e.target.value,target:''})}><option value="">{ar?'اختر نوعًا':'Choose a type'}</option>{Object.entries(targets).map(([key,value])=><option key={key} value={key}>{ar?value.ar:value.en}</option>)}</select></label><TargetPicker key={draft.type} entities={entities} value={draft.target} disabled={!spec} ar={ar} index={index} groups={spec?.collection==='groups'} onChange={id=>onChange({...draft,target:id})}/><label>{ar?'اليوم':'Day'}<select aria-label={`Rule day ${index+1}`} value={draft.day} onChange={e=>onChange({...draft,day:e.target.value})}><option value="">{ar?'اختر يومًا':'Choose a day'}</option>{context.calendar.days.map(d=><option key={d}>{d}</option>)}</select></label><label>{ar?'من':'Start time'}<select aria-label={`Rule start ${index+1}`} value={draft.start} onChange={e=>onChange({...draft,start:e.target.value})}><option value="">—</option>{hours.slice(0,-1).map(h=><option key={h} value={h}>{clock(h)}</option>)}</select></label><label>{ar?'إلى':'End time'}<select aria-label={`Rule end ${index+1}`} value={draft.end} onChange={e=>onChange({...draft,end:e.target.value})}><option value="">—</option>{hours.slice(1).map(h=><option key={h} value={h}>{clock(h)}</option>)}</select></label></div><button type="button" className="btn white" onClick={onRemove}>{ar?'إزالة القيد':'Remove rule'}</button></fieldset>;
}
