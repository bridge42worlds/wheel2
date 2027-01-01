'use strict';
const $=id=>document.getElementById(id);
const fmt=(v,d=0)=>Number.isFinite(v)?v.toLocaleString('ru-RU',{minimumFractionDigits:d,maximumFractionDigits:d}):'—';
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const text=(id,v)=>$(id).textContent=v;
function tag(id,label,style='') { text(id,label); $(id).className='tag '+style; }
const api=async (path,body)=>{
  const r=await fetch('/api/'+path,{method:body?'POST':'GET',cache:'no-store',
    headers:body?{'Content-Type':'application/json'}:{},body:body?JSON.stringify(body):null,
    signal:AbortSignal.timeout(body?12000:4500)});
  const d=await r.json();
  if(!r.ok||d.ok===false) throw Error(d.error||'Нет ответа от сервера');
  return d;
};
let state=null, connected=false, updating=false, historyG=[], lastStop=0, lastUpdate=0;
const details=$('sheet');
function notice(message,bad=false) {
  $('notice').hidden=false; $('notice').className=bad?'bad':'good';
  $('notice').innerHTML=`<button aria-label="Скрыть сообщение">×</button>${esc(message)}`;
  $('notice').querySelector('button').onclick=()=>$('notice').hidden=true;
}
function warn(...items) {
  text('warning',items.filter(Boolean).join(' · ')); $('warning').hidden=!$('warning').textContent;
}
function modal(title,body,kind=''){
  text('title',title); $('error').hidden=true; $('body').innerHTML=body;
  details.className=kind==='map'?'wide':'';
  if(!details.open)details.showModal();
  details.scrollTop=0;
}
function error(e){if(details.open){text('error',e.message); $('error').hidden=false;}else notice(e.message,true);}
$('close').onclick=$('done').onclick=()=>details.close();
function pt(angle,r){
  const a=angle*Math.PI/180;
  return [180+Math.sin(a)*r,180-Math.cos(a)*r].map(x=>x.toFixed(2)).join(' ');
}
function arc(a,b,r,R,color){
  return `<path d="M${pt(a,R)} A${R} ${R} 0 0 1 ${pt(b,R)} L${pt(b,r)} A${r} ${r} 0 0 0 ${pt(a,r)} Z" fill="${color}"/>`;
}
function label(angle,r,value,size){
  const [x,y]=pt(angle,r).split(' ');
  return `<text x="${x}" y="${y}" font-size="${size}">${value}</text>`;
}
function quality(a,p){
  if(!a.live)return 'Нет связи';
  if(a.bw?.fault)return 'Ошибка платы';
  if(a.bc)return a.bc.mask!==15?'Неполная ячейка':a.bc.n?'Данные XYZ':'Ожидание';
  if(!a.bw?.armed)return 'Ожидание';
  return a.bw.ok?.[p.channel-1]?'Окно принято':'Нет окна';
}
function direction(agents){
  if(agents.length!==6||!agents.every(a=>a.bw?.rev && a.bw.rev===agents[0].bw.rev))return '';
  for(const reverse of [false,true]){
    if(agents.every(a=>{
      const order=a.places.map(p=>p.channel);
      return (reverse?order.reverse():order).join('')===String(a.bw.map);
    }))return reverse?'К питанию · 24 → 1':'От питания · 1 → 24';
  }
  return '';
}
function wheel(id,agents,m){
  let html=`<svg viewBox="0 0 360 360" role="group" aria-label="${agents.length?'Места от ввода питания':'Без карты'}">`;
  if(agents.length){
    agents.forEach((a,i)=>{
      const start=i*60, fault=a.bw?.fault||a.bc&&a.bc.mask!==15;
      const bg=fault?'#ae4334':a.live?'#0d524d':'#203b50';
      html+=`<g class="cell" data-id="${a.agent}" tabindex="0" role="button" aria-label="Агент №${a.agent}, открыть каналы">`;
      html+=arc(start+.8,start+59.2,93,133,bg);
      html+=label(start+30,113,'№'+a.agent,14);
      a.places.forEach(p=>{
        const deg=(p.place-1)*15;
        const bad=a.bw?.armed && a.bw.ok && !a.bw.ok[p.channel-1] || a.bc && !(a.bc.mask & (1<<(p.channel-1)));
        const color=bad?'#bf522e':p.name[0]==='A'?'#047670':'#7157ae';
        html+=`<g><title>Место ${p.place} · №${a.agent} · ${p.name} · ${quality(a,p)}</title>${arc(deg+.5,deg+14.5,136,165,color)}${label(deg+7.5,150,p.place,14)}</g>`;
      });
      if(a.live)html+=`<circle cx="${pt(start+30,86).split(' ')[0]}" cy="${pt(start+30,86).split(' ')[1]}" r="3.8" fill="#1a9579"/>`;
      html+='</g>';
    });
    html+='<path d="M173 3h14l-7 12z" fill="#ce6d23"><title>Ввод питания</title></path>';
  }else{
    for(let i=0;i<24;i++)html+=arc(i*15+.7,i*15+14.3,136,165,i%2?'#e5e7ef':'#e1ebeb');
    for(let i=0;i<6;i++)html+=arc(i*60+1,i*60+59,93,133,'#d1dce2');
    html+='<circle cx="180" cy="180" r="83" fill="none" stroke="#cad8de" stroke-dasharray="3 5"/>';
  }
  const dir=direction(agents);
  const periods=agents.filter(a=>!a.fw.startsWith('bmi-sim')&&a.bw?.rev&&a.bw.armed>0&&(a.bw.dual?!a.bw.dual.done:a.bw.armed<(a.bw.target??240))&&a.bw.period>0&&!a.bw.fault)
      .map(a=>a.bw.period).sort((a,b)=>a-b);
  const usePeriod=!Number.isFinite(m?.meas)&&dir&&periods.length>=3;
  const speed=usePeriod?60e6/periods[Math.floor(periods.length/2)]:m?.meas;
  html+=`<text x="180" y="163" class="speed">${fmt(speed,1)}</text>
    <text x="180" y="197" class="hint">об/мин${usePeriod?' · по окнам':''}</text>
    <text x="180" y="228" class="hint">${dir||(!agents.length?'Без карты':agents.some(a=>a.live)?'Ждём профиль':'Нет связи')}</text></svg>`;
  const active=$(id).contains(document.activeElement)?document.activeElement.dataset.id:null;
  if($(id)._svg===html)return;
  $(id)._svg=html; $(id).innerHTML=html;
  if(active)$(id).querySelector('[data-id="'+active+'"]')?.focus({preventScroll:true});
}
function inspect(id,num){
  const a=(num===1?state?.agents:state?.agents2)?.find(a=>a.agent===id);
  if(!a)return;
  const pin=[22,23].includes(id)?'D4 / D1':'D4 / D5';
  const empty=(a.bw?.capture||a.bw?.sim)?.empty_windows;
  const counts=a.bw?.dual?a.bw.frames:a.bw?.counts;
  const info=a.places.map(p=>`<tr><td>${p.place}</td><td>${p.name}</td><td>${quality(a,p)}</td><td>${fmt(counts?.[p.channel-1])}</td>${empty?'<td>'+fmt(empty[p.channel-1])+'</td>':''}</tr>`).join('');
  modal('Агент №'+id,`<p class="note">${num===1?'Шина A · '+pin+' &nbsp; Шина B · D8 / D9':'Колесо 2 · порядок от питания'}</p><table><thead><tr><th>Место</th><th>Канал</th><th>Состояние</th><th>${a.bw?.dual?'Кадров XYZ':'Простых'}</th>${empty?'<th>Нулей</th>':''}</tr></thead><tbody>${info}</tbody></table>
    ${empty?'<p class="note">Нули — полные окна без находок. Счётчики датчиков включают подготовительный проход.</p>':''}
    <p class="note">${a.live?esc(a.fw)+' · '+fmt(a.temp,1)+' °C':'Последних данных нет'} · Снимок на момент открытия</p>
    <a href="${tuningUrl(num)}" target="_blank">Открыть диагностику ↗</a>`);
}
for(const [i,ring] of ['first','second'].entries()){
  $(ring).onclick=e=>{const g=e.target.closest('.cell');if(g)inspect(+g.dataset.id,i+1);};
  $(ring).onkeydown=e=>{if(e.target.dataset.id && ['Enter',' '].includes(e.key)){e.preventDefault();inspect(+e.target.dataset.id,i+1);}};
}
function tuningUrl(i){
  const file=state?.recommendations?.[i]?.profile;
  return '/bmi-cal?wheel='+i+(file?'&profile='+encodeURIComponent(file):'')+'#geometry';
}
function tuning(i,mapped){
  const a=state?.recommendations?.[i], link=$('tuning'+i);
  link.hidden=!mapped;
  if(!mapped)return;
  link.href=tuningUrl(i);
  link.title=a?'Последний сохранённый профиль · '+a.profile:'Сначала сохраните калибровку';
  link.classList.toggle('issue',!!a&&(!a.ready||!a.within_speed||a.moves>0));
  const warning=a?.gaps?'Разрывы · '+a.gaps:!a?.ready?'Проверить стыки':!a.within_speed?'Вне диапазона':
    a.moves?'Сдвиги · '+a.moves:'Стыки в норме';
  link.textContent=(!a?'Расчёт по 24 датчикам':a.error?'Проверить калибровку':
    'Расчёт '+fmt(a.rpm,2)+' об/мин · '+warning)+' ↗';
}
$('diagram').onclick=()=>modal('Первое колесо · от ввода питания',
  '<a href="/docs/img/wheel1_map.svg" target="_blank"><img alt="Распайка и направления прохода" src="/docs/img/wheel1_map.svg"></a><p class="note">Знак + означает SA0 на 3,3 В, − означает SA0 на земле. Шаг 15° показан условно.</p><a href="/docs/bmi_windows.html" target="docs">Инструкция по монтажу ↗</a>','map');
function drive(i,m,c){
  const mode=m?.eff||m?.mode;
  const word=!state?.motors.agents.some(a=>a.alive)?'—':{off:'выкл',pwm:'ШИМ '+fmt(m?.duty)+' ‰',rpm:fmt(m?.rpm,1)+' об/мин',zerog:'по радиусу'}[mode]||'—';
  const field=!coilReady(i)?'—':c?.state==='off'?'выкл':c?esc(c.state)+' '+fmt(c.level/10)+' %':'—';
  $('drive'+i).innerHTML=`<span>Мотор <b>${word}</b></span><span>Поле <b>${field}</b></span>`;
  $('drive'+i).title='Задания контроллера. Прочерк означает отсутствие связи. Обороты показаны отдельно.';
}
function pairMode(s){
  return [...(s?.agents||[]),...(s?.agents2||[])].some(a=>a.live&&['bmi-dual2','mpu-dual2'].includes(a.fw));
}
function pairedRun(s){
  const all=[...(s.agents||[]),...(s.agents2||[])];
  const fresh=all.filter(a=>a.live&&a.bw?.dual?.confirmed!=null);
  const p=fresh.map(a=>a.bw).filter(b=>b.rev);
  const same=p.length===12&&new Set(p.map(b=>b.rev)).size===1&&new Set(p.map(b=>b.dual.slot)).size===12;
  const fault=p.some(b=>b.fault||b.miss), done=same&&p.every(b=>b.dual.done&&b.dual.confirmed>0&&b.dual.confirmed===p[0].dual.confirmed&&b.dual.confirmed===b.dual.aired&&b.dual.confirmed===b.dual.groups);
  const live=(s.agents||[]).filter(a=>a.live).length;
  tag('online',live+' / 6 на связи',live===6?'good':'warn');
  tag('phase',!connected?'Нет связи':fault?'Ошибка':!p.length?'Ожидание':!same?'Частичные данные':
    done?'Залпы завершены':'Сбор и залпы',fault?'bad':same?'good':'');
  const minTurns=i=>same?Math.min(...p.filter(b=>Math.floor(b.dual.slot/6)===i).map(b=>b.dual.consumed)):'—';
  const windows=p.reduce((n,b)=>n+4*b.dual.consumed,0);
  const tail=p.reduce((n,b)=>n+4*b.dual.tail,0);
  const metrics=[['Оборотов · 1 / 2',minTurns(0)+' / '+minTurns(1)],['Окон в счёте',fmt(windows)],
    ['В очереди, окон',fmt(tail)],['Простых ABS',fmt(p.reduce((n,b)=>n+b.abs,0))]];
  $('metrics').innerHTML=metrics.map(([k,v])=>`<div><small>${k}</small><strong>${v}</strong></div>`).join('');
  $('primeWatch').hidden=true;
  const closed=same?Math.min(...p.map(b=>b.dual.confirmed)):0;
  text('runInfo',same?'Залпов с подтверждением 12/12 · '+closed+' · от '+p[0].dual.n+' об. · ESP-NOW':'Свежие отчёты одной серии нужны от всех 12 плат');
}
function run(s){
  const dual=pairMode(s);
  text('seriesScope',dual?'· Два колеса':'· Колесо 1');
  $('agentDetails').href=dual?'/bmi-cal#dualPanel':'/bmi-cal';
  if(dual)return pairedRun(s);
  const as=s?.agents||[], packets=as.map(a=>a.bw).filter(p=>p?.rev);
  const same=packets.length===6&&packets.every(p=>p.rev===packets[0].rev);
  const ex=s?.exchange;
  const fault=as.some(a=>a.bw?.fault);
  const live=as.filter(a=>a.live).length;
  const mode=as.some(a=>a.live&&a.fw.startsWith('bmi-sim'))?'Стенд':'Серия';
  const movement=packets.some(p=>p.armed<(p.target??240)&&!p.fault);
  const shown=!connected?'Нет связи':fault?'Ошибка':s.calibration?'Калибровка':s.recording?'Запись фона':movement?mode+' · сбор':
    packets.length? (same?'Сбор окон окончен':'Частичные данные'):'Ожидание';
  tag('phase',shown,fault?'bad':movement||s?.calibration?'good':'');
  tag('online',live+' / 6 на связи',live===6?'good':live?'warn':'');
  const ready=as.reduce((n,a)=>n+a.places.filter(p=>['Данные XYZ','Окно принято'].includes(quality(a,p))).length,0);
  const radio=same&&packets.every(p=>p.radio===packets[0].radio)?packets[0].radio:null;
  const single=radio==='N2'||radio==='U2',done=single?ex?.sent:ex?.heard;
  const values=[['Датчики',ready+' / 24'],['Обороты',fmt(ex?.turns)],
    single?['Передача','Свои']:['Простых в таблице',fmt(ex?.total)],
    [single?'В очереди 6 из 6':'Обмен 6 из 6',done==null?'—':fmt(done)+' / '+fmt(ex.sample)]];
  $('metrics').innerHTML=values.map(([k,v])=>`<div><small>${k}</small><strong>${v}</strong></div>`).join('');
  let note=direction(as)||(same?'18° · ±8 g · модуль и соседи':'Автоматический опыт · сектор 15° · ±2 g');
  if(radio)note+=' · '+(radio[0]==='N'?'ESP-NOW':'UDP')+(single?' · без повторного залпа':' · общая таблица');
  if(same&&s.primes?.revision===packets[0].rev&&s.primes.via===10){
    const bridge=s.motors.agents.find(a=>a.id===10&&a.alive)?.bridge;
    note+=bridge?.bwr===s.primes.revision?' · Мост №10 · потери '+fmt(bridge.bwd):' · Мост №10 неактивен';
  }
  if(ex?.turns>256)note+=' · последние '+ex.sample+' оборотов';
  if(!same&&packets.length)note='Нет единой ревизии шести плат';
  if(mode==='Стенд')note='Эмуляция · '+note;
  text('runInfo',note);
  renderPrimes(s?.primes,packets);
}
function renderPrimes(p,packets){
  const box=$('primeWatch');
  box.hidden=!p||packets.some(b=>b.rev!==p.revision);
  if(box.hidden)return;
  const r=p.last, ev=p.last_event, show=v=>Number.isFinite(v)?fmt(v,2)+' %':'—';
  const phase={waiting:'Ждём пакеты',receiving:'Идёт сбор',finished:'Итог',timeout:'Нет новых пакетов',stopped:'Остановлено',error:'Ошибка записи'};
  const zeros=p.zeros?.reduce((a,b)=>a+b,0)??0;
  box.dataset.warn=p.error||p.state==='timeout'||zeros||p.partial||p.missed?'yes':'no';
  text('primeSummary','Простые · '+(phase[p.state]||'')+(r?
    ' · полных оборотов '+fmt(p.complete)+' / '+fmt(p.closed)+' · нулей у агентов '+fmt(zeros):''));
  if(p.error||!r){
    text('primeDetails',p.error||'Ожидаем исходные таблицы шести агентов. Отсутствие пакета не считается нулём.');
    return;
  }
  const ids=slots=>slots.map(i=>'№'+fmt(p.agents[i])).join(', ');
  const changes=ev?[['Ноль',ev.zero],['Ниже обычного',ev.low],['Выше обычного',ev.high]]
    .filter(([,v])=>v?.length).map(([k,v])=>k+' у '+ids(v)).join(' · '):'';
  const cells=p.agents.map((id,i)=>'<span>№'+fmt(id)+'<b>'+fmt(r.counts[i])+'</b></span>').join('');
  const lines=[
    '<b>Оборот '+fmt(r.turn)+'</b> · Находки до обмена с повторами',
    '<div class="cells">'+cells+'</div>',
    r.complete?'Разных простых '+fmt(r.unique)+' · У двух и более агентов '+fmt(r.shared2)+
      ' · У трёх и более '+fmt(r.shared3)+' · У всех шести '+fmt(r.shared6):
      r.conflict?'Данные противоречат друг другу. Оборот исключён.':'Часть данных отсутствует. Оборот исключён из сравнения.',
    r.examples?.length?'Примеры общих чисел · '+r.examples.map(v=>fmt(v)).join(', '):'',
    p.paired?'Среднее совпадение за '+fmt(p.paired)+' пар соседних оборотов · В одном обороте <b>'+show(p.same_pct)+
      '</b> · Со сдвигом на оборот <b>'+show(p.lag_pct)+'</b>':'Для сравнения нужны соседние полные обороты с находками.',
    p.six?.turns?'Хотя бы одно общее число у всех шести · В одном обороте <b>'+fmt(p.six.aligned)+' / '+fmt(p.six.turns)+
      '</b> · В разных оборотах <b>'+fmt(p.six.shifted)+' / '+fmt(p.six.turns)+'</b>':'',
    changes?'Последняя отметка · Оборот '+fmt(ev.turn)+' · '+changes:'',
    'Пустых таблиц всего колеса '+fmt(p.empty)+' · Неполных оборотов '+fmt(p.partial)+' · Без пакетов '+fmt(p.missed),
    '<span class="note">Для совпадений каждое число учитывается один раз на агента. Сдвиг даёт ориентир для сравнения. Окна ячеек проходят по очереди. <a href="/docs/bmi_windows.html#совпадения-простых" target="docs">Методика ↗</a></span>'
  ];
  $('primeDetails').innerHTML=lines.filter(Boolean).map(t=>t.startsWith('<div')?t:'<p>'+t+'</p>').join('');
}
function trend(primary,now){
  if(!primary.live)historyG=[];
  if(primary.live&&primary.time&&primary.g!=null&&historyG.at(-1)?.time!==primary.time)
    historyG.push({time:primary.time,v:primary.g});
  historyG=historyG.filter(h=>h.time>now-120);
  if(historyG.length<2){$('trend').innerHTML=`<span>${primary.live?'Копится история':'Нет свежих данных'}</span>`;return;}
  const min=Math.min(...historyG.map(h=>h.v)), max=Math.max(...historyG.map(h=>h.v)), span=Math.max(max-min,.00001);
  let path='';
  historyG.forEach(({time,v},i)=>{
    const x=320*(time-now+120)/120, y=50-75*(v-(max+min)/2)/span;
    path+=(i&&time-historyG[i-1].time<16?'L':'M')+x+' '+y;
  });
  $('trend').innerHTML=`<svg viewBox="0 0 320 100" preserveAspectRatio="none"><title>Вертикальная компонента за 2 мин · ${fmt(min,6)}…${fmt(max,6)} g</title><path d="${path}" fill="none" stroke="#00746e" stroke-width="2"/></svg>`;
}
function point(channel,name,g,info=''){
  return `<div class="point" title="${esc(info)}"><em class="${channel.startsWith('№')?'single':channel[0]==='B'?'busB':''}">${esc(channel)}</em><span>${esc(name)}</span><strong class="${g==null?'muted':''}">${g==null?'—':fmt(g,5)+' g'}</strong></div>`;
}
function witnesses(s){
  const p=s?.primary||{};
  tag('mainStatus',p.live?'На связи':'Нет связи',p.live?'good':'');
  text('g',fmt(p.g,6)); text('delta',p.delta==null?'Δ —':'Δ '+fmt(p.delta,1)+' мкg');
  trend(p,s?.timestamp);
  text('mainText',p.live?p.text:'ADXL355 · главный датчик');
  staticAxes(s);
  let html='';
  for(const cell of s?.cells||[]){
    if(cell.kind==='mpu'||cell.kind==='icm')continue;
    if(cell.kind==='bmi'&&(!cell.data||s.static_four?.some(c=>c.agent===cell.agent)))continue;
    const bmi=cell.kind==='bmi';
    const label=bmi?'BMI160 · |a|':'Статика · вертикаль';
    html+=`<div class="group">${label} · ${cell.agent?'№'+cell.agent:'плата не назначена'}${cell.agent&&!cell.data?' · нет данных':''}${bmi&&cell.data&&cell.data.mask!==15?' · проверьте шину':''}</div>`;
    cell.names.forEach((name,i)=>{
      html+=point(bmi?['A68','B68','A69','B69'][i]:'№'+(cell.agent||'—'),name,bmi?cell.data?.g[i]:cell.data?.g,
        bmi?'Среднее модуля по последнему пакету BMI160':'Вертикальная компонента');
    });
  }
  if(s?.others.length)html+='<div class="group">Другие датчики · вертикаль</div>';
  for(const a of s?.others||[])html+=point('№'+a.agent,a.agent===9?'Телефон':'Статический датчик',a.g,a.text);
  $('points').innerHTML=html;
}
function measuredField(id,agents){
  const box=$('fieldRead'+id);
  const rows=agents.filter(a=>a.magnetometer).map(a=>{
    const m=a.magnetometer;
    const name='Поле · №'+esc(a.agent);
    if(!m.fresh) return '<div>'+name+' · нет свежих данных ('+fmt(m.age)+' с)</div>';
    const axes=m.ut.map((value,i)=>'XYZ'[i]+' '+fmt(value,1)).join(' · ');
    return '<div><div class="line"><b>'+name+'</b><strong>'+
      (m.clipped?'Насыщение':'|B| '+fmt(m.magnitude,1)+' мкТл')+
      '</strong></div><div>'+axes+' мкТл</div><small>MLX90393 · '+fmt(m.temp,1)+
      ' °C · '+fmt(m.age)+' с назад</small>'+
      '<button data-align="'+esc(a.agent)+'">Ориентация по полю</button></div>';
  });
  box.hidden=!rows.length;
  box.innerHTML=rows.join('');
  for(const b of box.querySelectorAll('[data-align]'))b.onclick=()=>openFieldGuide(id,Number(b.dataset.align));
}
function rimReference(ref){
  if(!ref)return '';
  const base=Number.isFinite(ref.base)?'Эталон тока '+fmt(ref.base,1)+' мА':'';
  // Once the rim is isolated the existing reference remains in force.
  if(base && ref.phase==='waiting')return base;
  const progress={
    waiting:'Ждём платы '+(ref.missing||[]).map(id=>'№'+id).join(', '),
    settling:'Стабилизация тока · '+ref.settle_left+' с',
    sampling:'Замеры тока · '+ref.samples+' из '+ref.required,
    stale:'Нет свежего замера тока',
    high:'Ток выше порога'
  }[ref.phase];
  return [base,progress].filter(Boolean).join(' · ');
}
function render(s){
  const experiment=s?.threshold;
  showTrial(experiment);
  if(experiment){
    if(lastExperiment && !experiment.active && experiment.log && !experiment.progress?.phase?.startsWith('Настройка'))
      openJournal(experiment.log.split('.')[0]);
    lastExperiment=!!experiment.active;
  }
  const as=s?.agents||[],w=s?.motors.wheels||{},coils=s?.coils.wheels||{};
  const second=s?.agents2||[], live2=second.filter(a=>a.live).length;
  wheel('first',as,w.a);wheel('second',second,w.b);
  $('card2').classList.toggle('pending',!second.length);
  tag('online2',second.length?live2+' / 6 на связи':'В сборке',live2===6?'good':live2?'warn':'');
  const quiet=experiment?.active?experiment.progress?.isolated||[]:[];
  for(const k of quiet)tag(k===1?'online':'online2','Автономно · без телеметрии','good');
  const model2=s?.wheel_models?.[2];
  const label2=['BMI160','MPU6500'].includes(model2)?'24 '+model2:model2==='mixed'?'Разные модели':'24 места';
  $('legend2').innerHTML=second.length?'<i class="a"></i>Шина A<i class="b"></i>Шина B<span>·</span>'+label2:'Карта после маркировки';
  for(const i of [1,2]){
    passportButton(i,experiment?.geometry?.[i]);
    passportButton(i,experiment?.reverse_geometry?.[i],true);
  }
  tuning(1,!!as.length);tuning(2,!!second.length);
  drive(1,w.a,coils[1]);drive(2,w.b,coils[2]);
  measuredField(1,as);measuredField(2,second);
  if(details.open)$('rimGuide')?.refresh?.();
  const meters=s?.tachometers||[];
  $('tachometers').hidden=!meters.length;
  $('tachometers').innerHTML=meters.map(m=>{
    const rpm=v=>v==null?'—':fmt(v,2);
    const power=m.volts==null?'INA219 · —':fmt(m.volts,2)+' В · '+fmt(m.current,1)+' мА · '+fmt(m.charge,1)+' мА·ч';
    const ref=m.live&&s.safety.on&&rimReference(s.safety.rim_current?.[m.id]);
    return '<div class="line"><b>№'+esc(String(m.id))+' · '+(m.coil?'Катушка':'Батарея обода')+'</b><span>'+power+'</span></div>'+
      (ref?'<div class="line"><small>'+esc(ref)+'</small></div>':'')+
      '<div class="line"><span>Гироскоп '+rpm(m.gyro)+' об/мин</span><span>По периоду '+rpm(m.period)+' об/мин</span>'+
      '<small>'+(!m.live?'Нет связи':!m.ready?'Нет данных BMI160':'Ошибок чтения '+m.errors)+'</small></div>';
  }).join('');
  run(s);witnesses(s);
  text('safety',!s?'Защита · нет данных':s.safety.on?'Защита включена':'Защита выключена');
  const temps=as.concat(second).map(a=>a.temp).filter(Number.isFinite);
  text('heat',quiet.length?'Температура обода · местный контроль':temps.length?'Макс. температура плат '+fmt(Math.max(...temps),1)+' °C':'');
  if(s){
    const alarm=s.safety.latched?.length?s.safety.alarms.at(-1)?.text||'Сработала защита':'';
    warn(alarm,!s.safety.on&&'Защита выключена',s.static_error,s.program&&'Активна программа или сессия',
      ['dev','maybe','dist','inst'].includes(s.primary.status)&&'Проверьте статику №8',
      as.some(a=>a.bw?.fault)&&'Ошибка сбора на колесе 1',second.some(a=>a.bw?.fault)&&'Ошибка сбора на колесе 2');
  }
}
async function refresh(){
  if(updating)return;
  updating=true;
  try{
    const data=await api('station');
    state=data; connected=true; lastUpdate=Date.now();
    render(data); tag('connection','Сервер','good');
    text('clock',new Date(data.timestamp*1000).toLocaleTimeString('ru-RU'));
  }catch(e){
    connected=false; state=null; render(null);
    tag('connection','Офлайн','bad'); text('clock','—');
    warn('Сервер недоступен. Показания и состояние установки неизвестны.');
  }finally{updating=false;if(details.open)$('autoForm')?.refreshReady?.();}
}
function available(){
  if(connected&&state&&Date.now()-lastUpdate<6000)return true;
  notice('Нет свежего ответа сервера. Проверьте соединение.',true);return false;
}
function requireIdle(){
  if(!state||!connected||Date.now()-lastUpdate>6000)throw Error('Обновите связь с сервером');
  if(!state.safety.on||state.safety.latched?.length)throw Error('Проверьте состояние защиты');
  if(state.recording||state.program)throw Error('Завершите запись эталона или текущую программу');
}
async function command(button,url,payload,message){
  const stamp=lastStop;
  button.disabled=true;
  try{
    const result=await api(url,payload);
    if(stamp!==lastStop)return;
    details.close();
    notice(typeof message==='function'?message(result):message);
    await refresh();
  }catch(e){error(e);}finally{button.disabled=false;}
}
async function halt(){
  lastStop++;
  if(details.open)details.close();
  notice('Отправляю команды остановки…');
  try{
    const r=await api('station',{action:'stop'});
    const missing=r.offline.length?'Вне сети №'+r.offline.join(', №'):'';
    const failed=r.failed.join(' · ');
    notice(['Запрошена остановка моторов, поля и сбора. Проверьте остановку на установке.',missing,failed].filter(Boolean).join(' '),!!(missing||failed));
    await refresh();
  }catch(e){notice('Остановка не подтверждена. Проверьте установку на месте. '+e.message,true);}
}
$('stop').onclick=$('stopInside').onclick=halt;
function motorReady(){
  return state?.motors?.agents?.some(a=>a.alive)&&state.motors.pair==='free'&&!state.motors.phase_on&&!state.motors.mod;
}
function coilReady(i){return state?.coils?.agents?.[i]?.alive;}
$('manual').onclick=()=>{
  if(!available())return;
  modal('Ручное управление',`<form id="motorForm">
    <label>Колесо<select id="which"><option value="1">1 · BMI160</option><option value="2">2 · ${state.wheel_models?.[2]==='MPU6500'?'MPU6500':state.agents2?.length?'24 места':'в сборке'}</option></select></label>
    <h3>Вращение</h3>
    <div class="line"><label>Режим<select id="mode"><option value="pwm">ШИМ, ‰</option><option value="rpm">Об/мин</option><option value="zerog">По радиусу</option></select></label>
    <label id="setBox">Задание<input type="number" id="setpoint" required></label>
    <label>Направление<select id="rotation"><option value="1">Прямое</option><option value="-1">Обратное</option></select></label></div>
    <div class="line"><button type="button" id="fillRpm" hidden></button><a id="motorProfile" target="_blank">Профиль ↗</a></div>
    <small id="rpmNote"></small>
    <div class="line"><button class="primary" id="applyMotor">Применить</button><button type="button" id="offMotor">Стоп моторов</button></div>
    <small id="motorNote"></small></form><hr>
    <form id="coilForm"><h3>Постоянное поле</h3><div class="line">
    <label>Полярность<select id="polarity"><option value="+">Прямая (+)</option><option value="-">Обратная (−)</option></select></label>
    <label>Уровень, %<input type="number" required min="5" max="100" id="level"></label></div>
    <div class="line"><button class="primary" id="applyCoil">Подать поле</button><button type="button" id="offCoil">Выключить поле</button></div>
    <small id="coilNote"></small></form><hr>
    <div class="line"><a href="/bmi-cal" target="_blank">Калибровка ↗</a><a href="/acc" target="_blank">Эталон статики ↗</a><a href="/archive" target="_blank">Сервисный пульт ↗</a></div>`,'manual');
  const wheel=()=>$('which').value==='1'?'a':'b';
  let filled=null;
  function setMode(){
    filled=null;
    const mode=$('mode').value;
    const rpm=mode==='rpm';
    $('setBox').hidden=mode==='zerog';
    $('setBox').style.display=mode==='zerog'?'none':'flex';
    const field=$('setpoint');
    field.disabled=mode==='zerog';
    field.min=rpm?'0.1':'1';field.max=rpm?state.motors.rpm_full:1000;field.step=rpm?'0.01':'1';
    field.value='';field.placeholder=rpm?'об/мин':'1–1000';
    const i=$('which').value,a=state.recommendations?.[i];
    const ok=a?.ready&&a.within_speed&&Number.isFinite(a.rpm)&&a.rpm<=state.motors.rpm_full;
    $('fillRpm').hidden=!ok;
    $('motorProfile').href=tuningUrl(i);
    text('fillRpm',ok?'Подставить '+fmt(a.rpm,2)+' об/мин':'');
    text('rpmNote',mode==='zerog'?'«По радиусу» использует обод или резервную настройку. Для расчёта по 24 датчикам выберите подстановку.':
      ok?'По 24 датчикам · '+a.profile+' · подстановка без запуска':a?'Проверьте калибровку и рабочий диапазон скорости.':'Нет сохранённой калибровки этого колеса.');
  }
  $('fillRpm').onclick=()=>{
    if(!available())return;
    const i=$('which').value,a=state.recommendations?.[i];
    if(!a?.ready||!a.within_speed||!Number.isFinite(a.rpm)||a.rpm>state.motors.rpm_full){setMode();return;}
    $('mode').value='rpm';setMode();
    $('setpoint').value=a.rpm.toFixed(2);
    filled=a.profile;
  };
  $('setpoint').oninput=()=>{filled=null;};
  function select(){
    if(!state)return;
    const i=$('which').value;
    const m=state.motors.wheels[wheel()],c=state.coils.wheels[i];
    $('mode').value=m.mode==='off'?'pwm':m.mode;
    $('rotation').value=m.dir;
    $('polarity').value=c.state==='-'?'-':'+';
    $('level').value='';
    $('applyMotor').disabled=!motorReady();$('applyCoil').disabled=!coilReady(i);
    text('motorNote',motorReady()?'Задание применяется только к выбранному колесу.':'Нужны связь с контроллером и независимый режим моторов.');
    text('coilNote',coilReady(i)?'Постоянное поле выбранного колеса.':'Нет связи с контроллером обмотки.');
    setMode();
  }
  $('mode').onchange=setMode;$('which').onchange=select;select();
  $('offMotor').onclick=e=>command(e.currentTarget,'motors',{stop:true},'Запрошена остановка обоих моторов.');
  $('offCoil').onclick=e=>command(e.currentTarget,'coils',{wheel:$('which').value,state:'off'},'Выключение поля запрошено для выбранного колеса.');
  $('motorForm').onsubmit=e=>{
    e.preventDefault();
    try{
      requireIdle();
      const i=$('which').value, mode=$('mode').value,dir=+$('rotation').value;
      if(filled){
        const a=state.recommendations?.[i];
        if(!a?.ready||!a.within_speed||a.profile!==filled||a.rpm.toFixed(2)!==$('setpoint').value)
          throw Error('Калибровка изменилась. Повторите подстановку.');
      }
      if(!motorReady())throw Error('Контроллер недоступен или колёса связаны');
      const m=state.motors.wheels[wheel()];
      if((m.duty||m.mode!=='off')&&m.dir!==dir)throw Error('Сначала остановите мотор и дождитесь полной остановки');
      const target=mode==='zerog'?'по радиусу':$('setpoint').value+(mode==='rpm'?' об/мин':' ‰');
      if(!confirm('Колесо '+i+' · '+target+' · '+(dir===1?'прямое':'обратное')+' направление. Запустить вращение?'))return;
      const body={wheel:wheel(),mode,dir,flip:0,zg:0};
      if(mode!=='zerog')body[mode]=+$('setpoint').value;
      command($('applyMotor'),'motors',body,'Задание мотора отправлено. Проверьте фактическое вращение.');
    }catch(e){error(e);}
  };
  $('coilForm').onsubmit=e=>{
    e.preventDefault();
    try{
      requireIdle();
      const wheel=$('which').value,polarity=$('polarity').value,level=+$('level').value;
      if(!coilReady(wheel))throw Error('Нет связи с контроллером обмотки');
      if(confirm('Подать поле на колесо '+wheel+' · '+polarity+' · '+level+' %?'))
        command($('applyCoil'),'coils',{wheel,state:polarity,level:level*10,ac:null},'Задание поля отправлено. Проверьте ток обмотки.');
    }catch(e){error(e);}
  };
};
const directions={from_supply:'От питания · 1 → 24',to_supply:'К питанию · 24 → 1'};
function checkSeries(){
  requireIdle();
  if(state.calibration)throw Error('Идёт калибровка');
  if(state.agents.length!==6)throw Error('Нет полной карты первого колеса');
  if(state.agents.some(a=>!a.live||!['bmi-air3','bmi-air4'].includes(a.fw)||a.fw!==state.agents[0].fw||!a.bw))throw Error('Для старта нужны свежие отчёты шести плат одной версии bmi-air3 или bmi-air4');
  if(state.agents.some(a=>a.bw.fault))throw Error('Ошибка на плате. Откройте диагностику.');
  if(state.agents.some(a=>a.bw.rev&&a.bw.armed<(a.bw.target??241)))throw Error('Уже идёт сбор');
}
$('series').onclick=()=>{
  if(!available())return;
  if(pairMode(state)){window.open('/bmi-cal#dualPanel','_blank','noopener');return;}
  const modern=state.agents.every(a=>a.fw==='bmi-air4');
  modal('Серия · Колесо 1',`<p class="desc">6 агентов · 24 BMI160 · окно 18° · ±8 g · модуль с соседями</p>
  <form id="seriesForm"><label>Порядок прохода верхней точки<select id="dir" required><option value="">Выберите направление</option>
  <option value="from_supply">От питания · 1 → 24</option><option value="to_supply">К питанию · 24 → 1</option></select></label>
  <label>Профиль калибровки<select id="profile" required></select></label>
  <label>Рабочих оборотов<input id="turns" type="number" value="240" min="1" max="3000" required></label>
  <div class="cols"><label>Канал<select id="transport">
  ${modern?'<option value="N">ESP-NOW 2.0</option>':''}<option value="U">Wi-Fi · UDP</option></select></label>
  <label>Излучение<select id="radiate"><option value="1">Общая таблица</option>
  ${modern?'<option value="2">Только свои числа</option>':''}</select></label></div>
  <label>Наблюдение<select id="observe"><option value="off">Без записи таблиц</option>
  <option value="on">Запись и сравнение</option></select></label>
  <small id="radioHint"></small>
  <small>Плюс один подготовительный оборот. Эта команда запускает только сбор и обмен. Вращение и поле управляются отдельно.</small>
  <div class="line"><button class="primary" id="startRun">Начать сбор</button><a href="/bmi-cal" target="_blank">Калибровка и диагностика ↗</a></div>
  <p class="note" id="preflight"></p></form>`,'series');
  function validate(){
    let hint='';
    try{checkSeries();}catch(e){hint=e.message;}
    const now=$('transport').value==='N',observe=$('observe').value==='on';
    if(!hint&&now&&state.agents.some(a=>a.bw?.now_v!==2))hint='Не все платы подтвердили ESP-NOW 2.0';
    if(!hint&&now&&observe&&!state.motors.agents.some(a=>a.alive&&a.id===10&&a.bridge?.bwm===1))
      hint='Для записи нужен мост №10. Доступен запуск без записи.';
    text('radioHint',($('radiate').value==='2'?'Один проход каждой локальной таблицы без обмена подтверждениями. ':'Каждый агент переизлучает общую таблицу. ')+
        (observe?(now?'Списки передаст мост №10.':'Сервер слушает UDP напрямую.'):'Сохраняется служебная телеметрия.'));
    const files=Object.keys(state?.profiles||{}).filter(n=>directions[state.profiles[n]]);
    if(!files.length)hint='Нет профиля первого колеса. Сначала проведите калибровку.';
    const options=files.filter(n=>state.profiles[n]===$('dir').value);
    const prev=$('profile').value;
    $('profile').replaceChildren(...(options.length?options.map(n=>new Option(n,n)):[new Option('Нет подходящего профиля','')]));
    if(options.includes(prev))$('profile').value=prev;
    $('startRun').disabled=!options.length||!!hint;
    text('preflight',hint);
  }
  if(!modern)$('observe').value='on';
  for(const id of ['dir','transport','radiate','observe'])$(id).onchange=validate;
  validate();
  $('seriesForm').onsubmit=e=>{
    e.preventDefault();
    try{
      checkSeries();
      const direction=$('dir').value,profile=$('profile').value,turns=+$('turns').value;
      if(!direction||state.profiles[profile]!==direction)throw Error('Проверьте направление и профиль');
      const mode=$('transport').value+$('radiate').value,observe=$('observe').value==='on';
      const labels=['transport','radiate','observe'].map(id=>$(id).selectedOptions[0].text).join(' · ');
      if(confirm('Колесо 1 · '+directions[direction]+' · '+turns+' оборотов. '+labels+'. Начать сбор?'))
        command($('startRun'),'bmi-cal',{action:'apply',wheel:1,direction,profile,turns,mode,observe},r=>'Команда отправлена на '+r.sent.length+' плат. '+(r.observer_warning||'Проверьте приём на экране калибровки.'));
    }catch(e){error(e);}
  };
};
$('positions').onclick=()=>{
  if(!available())return;
  modal('Точки статики',`<p class="desc">Центр закреплён за №8. Укажите номер неподвижного агента и положение каждого датчика относительно центра. Для будущей ячейки оставьте номер пустым.</p>
    <form id="locationForm"><div id="groups"></div>
    <div class="line" style="flex-wrap:wrap"><button type="button" id="addMpu">+ 2 MPU</button><button type="button" id="addIcm">+ 2 ICM</button><button type="button" id="addBmi">+ 4 BMI160</button><button type="button" id="addSingle">+ Датчик S</button></div>
    <small>Автоопределение по прошивке. Для пар MPU и ICM по одному датчику на шинах A и B. Подписи сохраняются в архиве следующих опытов. Датчик S · вертикальная компонента.</small>
    <button class="primary" id="savePoints">Сохранить точки</button></form>`,'positions');
  function add(kind,agent,names){
    const group=document.createElement('fieldset');group.dataset.kind=kind;
    const title={bmi:'4 × BMI160',mpu:'2 × MPU',icm:'2 × ICM-42688-P',single:'Один датчик S'}[kind];
    group.innerHTML=`<div class="line"><b>${esc(title)}</b><button type="button" class="link">Убрать</button></div>
      <label>Агент №<input class="agent" type="number" min="1" max="65535" placeholder="Не назначен" value="${agent??''}"></label>
      <div class="cols">${names.map((n,i)=>`<label>${kind==='bmi'?['A68','B68','A69','B69'][i]:kind==='single'?'Место':['A · D4/D5','B · D8/D9'][i]}<input class="name" required maxlength="48" value="${esc(n)}"></label>`).join('')}</div>`;
    group.querySelector('button').onclick=()=>group.remove();
    $('groups').append(group);
  }
  state.cells.forEach(c=>add(c.kind,c.agent,c.names));
  $('addBmi').onclick=()=>add('bmi',null,['За объёмом','Внизу между колёсами','В плоскости колеса','Дальний контроль']);
  $('addMpu').onclick=()=>add('mpu',null,['MPU A','MPU B']);
  $('addIcm').onclick=()=>add('icm',null,['ICM A','ICM B']);
  $('addSingle').onclick=()=>add('single',null,['Рядом с установкой']);
  $('locationForm').onsubmit=e=>{
    e.preventDefault();
    const groups=[...$('groups').children].map(g=>({kind:g.dataset.kind,agent:+g.querySelector('.agent').value||null,
      names:[...g.querySelectorAll('.name')].map(n=>n.value)}));
    command($('savePoints'),'station',{action:'positions',groups},'Расположение датчиков сохранено.');
  };
};
let lastExperiment=false, journalRequest=0;
refresh();
setInterval(refresh,1800);

function driveLabels(wheels,directions){
  return wheels.map(w=>'К'+w+({1:' +','-1':' −'}[directions?.[w]]||'')).join(' · ');
}
function fieldLabel(level){
  if(level==null)return '—';
  return level===0?'выкл.':(level>0?'+':'−')+Math.abs(level)+'%';
}
function plannedSettings(wheels,directions,fields){
  return wheels.map(w=>'К'+w+' · вращение '+(directions[w]===-1?'−':'+')+
    (fields?' · поле '+fieldLabel(fields[w]):'')).join('   /   ');
}
function stopLabel(s){
  const names={drive:'Привод',supervisor:'Контроль статуса',station:'Пульт',worker:'Сценарий',
    process:'Процесс',program:'Программа',safety:'Контроль установки',motors:'Управление мотором',unknown:'Источник неизвестен'};
  const t=s.ts?new Date(s.ts*1000).toLocaleTimeString('ru-RU')+' · ':'';
  const codes={stall:'ШИМ подан, движение не подтверждено',overspeed:'превышение допустимой скорости',
    clock:'изменилась группа синхронизации',sensor:'изменился счётчик ошибок обода',lost:'нет обратной связи'};
  const extra=[codes[s.code],Number.isFinite(s.rpm)?fmt(s.rpm,2)+' об/мин':'',
    Number.isFinite(s.peak)?'пик '+fmt(s.peak,2)+' об/мин':'',Number.isFinite(s.duty)?'ШИМ '+fmt(s.duty)+'‰':''];
  return [t+(names[s.source]||s.source),s.reason,...extra].filter(Boolean).join(' · ');
}
function showTrial(run){
  for(const id of ['setupWheel','experimentStart'])$(id).disabled=!run||run.active;
  $('trial').hidden=!run||run.status==='idle';
  if($('trial').hidden)return;
  const p=run.progress||{}, busy=run.active;
  const status={running:'Подготовка',stopped:'Остановлено',finished:'Готово',error:'Ошибка'};
  text('trialTitle',busy||run.status==='finished'?p.phase||status[run.status]:status[run.status]);
  const sec=p.remaining;
  tag('trialClock',busy&&Number.isFinite(sec)?Math.floor(sec/60)+':'+String(sec%60).padStart(2,'0'):status[run.status],run.stop||run.status==='error'?'bad':'good');
  const rates=Object.entries(p.rates||{}).map(([w,r])=>'Колесо '+w+' · '+fmt(r,1)+' об/мин');
  const drives=p.directions?'Задано · '+plannedSettings(p.wheels,p.directions,p.fields):'';
  text('trialResults',[drives,rates.join('     '),...(p.live||[]),...(p.notes||[])].filter(Boolean).join('\n'));
  const warnings=(p.alerts||[]).filter(x=>x!==run.stop?.reason);
  if(run.stop)warnings.unshift(stopLabel(run.stop));
  text('trialAlerts',warnings.join('\n')|| (run.status==='error'?'Проверьте журнал '+run.log:''));
}
function openTrial(prep){
  if(!available())return;
  const info=state.threshold;
  if(!info?.reverse_tuned)return notice('Для выбора направления требуется обновлённый сервер.',true);
  const field=w=>`<label>Полярность поля<select id="field${w}"><option value="0">Выключено</option><option value="1">Прямая (+)</option><option value="-1">Обратная (−)</option></select></label>
  <label id="levelRow${w}">ШИМ поля, %<input id="power${w}" type="number" min="5" max="100" step="1" inputmode="numeric" placeholder="5–100"></label>`;
  const controls=w=>`<fieldset id="wheelBox${w}"><legend>Колесо ${w}</legend><div class="line">
  <label>Вращение<select id="autoDir${w}"><option value="1">Прямое (+)</option><option value="-1">Обратное (−)</option></select></label>
  ${prep?'':field(w)}</div></fieldset>`;
  modal(prep?'Настроить колесо':'Провести эксперимент',`<form id="autoForm">
  <div class="cols"><label>Установка<select id="autoWheel"><option value="1">Колесо 1</option><option value="2">Колесо 2</option>
  ${prep?'':'<option value="12">Оба колеса</option>'}</select></label>
  ${prep?'':'<label>Время, мин<input id="autoMin" type="number" required min="0.25" step="0.25" max="5" value="1" inputmode="decimal"></label>'}</div>
  ${controls(1)}${controls(2)}
  <small>Вращение проверяйте визуально с одной стороны.${prep?'':' Полярность постоянного поля задаётся отдельно и зависит от подключения обмотки.'}</small>
  <div id="trialPreview"></div>
  <div id="trialReady" hidden></div>
  ${prep?'<p>Для паспорта — 50 и 58 об/мин. Для выбора скорости — от 64 до 72 об/мин с шагом 2. После стабилизации сравним окна всех 24 датчиков и сохраним лучшую уставку.</p>':`
  <label>Простые в эфире<select id="autoSource"><option value="direct">Только прямые</option><option value="mixed">Прямые и соседи чётных ±1</option></select></label>
  <fieldset><legend>Передача таблиц</legend>
  <label>Цикл<select id="pulseMode"><option value="pulse">Основной · 1 оборот × 16</option><option value="control">Контроль · 1 оборот × 1</option><option value="long">Длинная накачка · 5 оборотов × 16</option><option value="manual">Свои параметры</option><option value="timer">Прежний таймер · 882 мс</option></select></label>
  <div id="pulseOptions">
  <small id="pulseHint"></small>
  <details id="pulseDetails"><summary>Дополнительные параметры</summary>
  <div class="cols"><label>Накопление<select id="pulseSpan">
  <option value="1">1 оборот · 24 места</option><option value="2">2 оборота</option><option value="5">5 оборотов</option><option value="10">10 оборотов</option>
  <option value="30">30 секунд</option><option value="60">60 секунд</option></select></label>
  <label>Состав таблицы<select id="pulseValues"><option value="all">Все вхождения</option><option value="unique">Только различные</option></select></label></div>
  <div class="cols"><label>Проходов каждой платы<input type="number" id="pulsePasses" min="1" max="20" step="1" value="16" required inputmode="numeric"></label>
  <label>Шаг пакетов<select id="pulseStep"><option value="12">12 мс</option><option value="16">16 мс</option><option value="24" selected>24 мс</option><option value="32">32 мс</option></select></label></div>
  </details><small id="pulseReady" role="status"></small></div></fieldset>
  <label>Режим<select id="autonomy"><option value="normal">С записью</option><option value="island">Автономный обод</option></select></label>
  <div id="independentTach" hidden><details open><summary>Как пройдёт автономный опыт</summary>
  <ol><li>Проверьте крепление тахометра и выберите время. Для первого опыта — 1 минута, прямые простые, поле выключено.</li>
  <li>Для колеса 1 отдельно — одна ступень 68 об/мин, 10 секунд стабильного вращения и 4 секунды замера. Полный паспорт доступен через «Настроить колесо».</li>
  <li>После сверки тахометра ШИМ фиксируется. Метки даёт обод. №10, тахометр и сервер остаются на связи.</li>
  <li>По таймеру привод остановится. Дождитесь итогов со всех плат. При «Всё стоп» радиообмен обода может продолжаться до таймера.</li></ol>
  <a href="/docs/tablet.html" target="_blank" rel="noopener">Полная инструкция ↗</a></details>
  ${[1,2].map(w=>`<label id="tachRow${w}">Тахометр колеса ${w}<select id="tach${w}"><option value="">Выберите агента</option></select></label>`).join('')}</div>
  <label id="clockRow">Источник меток<select id="autoClock" aria-describedby="autoClockHint"><option value="motor">Агент №10</option>${info.rim_clock?'<option value="rim">Первый агент обода · cal-air5</option>':''}</select><small id="autoClockHint">В режиме записи телеметрия и защита привода активны.</small></label>
  <label id="timingRow">Начало накопления на двух колёсах<select id="autoTiming"><option value="independent">Раздельно · со сдвигом</option><option value="together">Вместе · общий старт</option></select>
  <small>Каждое колесо передаёт свою таблицу. В импульсном режиме момент готовности у каждого колеса свой.</small></label>
  <small id="recordNote">От 0,25 до 5 минут записи после разгона. Статика №8 записывается автоматически.</small>`}
  <small>Диапазон ±2 g · сектор ±7,5° · 0,15 g для сравнения · предел 80 об/мин</small>
  <strong id="trialSettings"></strong>
  <button id="startTrial" class="primary">${prep?'Начать настройку':'Начать эксперимент'}</button></form>`);
  const selected=()=>[...$('autoWheel').value].map(Number);
  const driveSign=w=>Number($('autoDir'+w).value);
  const directions=wheels=>Object.fromEntries(wheels.map(w=>[w,driveSign(w)]));
  function fields(wheels){
    return Object.fromEntries(wheels.map(w=>{
      const sign=Number($('field'+w).value), value=$('power'+w).value;
      return [w,sign===0?0:value?sign*Number(value):null];
    }));
  }
  function summary(){
    const wheels=selected();
    text('trialSettings',plannedSettings(wheels,directions(wheels),prep?null:fields(wheels)));
  }
  function update(){
    const wheels=selected(), current=state?.threshold||info, missing=wheels.includes(2)&&!current.second;
    for(const w of [1,2]){
      $('wheelBox'+w).hidden=$('wheelBox'+w).disabled=!wheels.includes(w);
    }
    summary();
    const profile=w=>driveSign(w)===-1
      ? {target:current.reverse_tuned?.[w],geo:current.reverse_geometry?.[w]}
      : {target:current.tuned?.[w],geo:current.geometry?.[w]};
    $('trialReady').hidden=true;
    const preview=wheels.map(w=>'Колесо '+w+' · '+(profile(w).target||68)+' об/мин').join('   /   ');
    text('trialPreview',missing?'Для второго колеса сначала сохраните карту 24 датчиков.':prep?'Настройка без поля · около четырёх минут':preview);
    $('startTrial').disabled=missing;
    if(prep)return;
    const island=$('autonomy').value==='island';
    $('independentTach').hidden=!island;
    $('recordNote').hidden=$('clockRow').hidden=island;
    for(const w of [1,2]){
      const enabled=island&&wheels.includes(w);
      $('tachRow'+w).hidden=!enabled;
      $('tach'+w).required=enabled;
    }
    if(island&&!missing){
      const issues=[], used=new Set(), meters=(state?.tachometers||[]).filter(t=>!t.coil);
      const motor=state?.motors?.agents?.find(a=>a.id===10);
      if(!motor?.alive)issues.push('№10 вне сети');
      else if(motor.bridge?.bwr!==0||motor.bridge?.bwr2!==0)issues.push('№10 · проверьте bmi-bridge4 и приём таблиц');
      const plan=wheels.map(w=>{
        const select=$('tach'+w), ids=meters.map(t=>t.id);
        if(w===1&&!ids.includes(29))ids.unshift(29);
        const signature=ids.join(',');
        if(select.dataset.ids!==signature){
          const last=select.value;
          select.replaceChildren(new Option('Выберите агента',''),...ids.map(i=>new Option('№'+i,i)));
          select.value=last&&ids.includes(+last)?last:w===1?'29':'';
          select.dataset.ids=signature;
        }
        const id=+select.value, agents=(w===1?state?.agents:state?.agents2)||[];
        const n=agents.filter(a=>a.live).length;
        if(n!==6)issues.push('К'+w+' · обод '+n+'/6');
        if(!id)issues.push('К'+w+' · выберите тахометр');
        else if(!meters.some(t=>t.id===id&&t.ready))issues.push('Тахометр №'+id+' не готов');
        else if(used.has(id))issues.push('Нужны разные тахометры');
        used.add(id);
        const {geo,target}=profile(w);
        if(w===1&&wheels.length===1)return 'К1 · одна ступень 68 об/мин · '+(geo&&!geo.archive&&geo.target===68&&target===68?'с паспортом':'фаза по сигналу');
        return 'К'+w+' · '+(geo&&!geo.archive&&target&&geo.target===target?'паспорт · '+target+' об/мин':'автонастройка 50–72 об/мин, около 4 минут сверх опыта');
      });
      text('trialPreview',plan.join(' / '));
      $('trialReady').hidden=false;
      text('trialReady',issues.length?issues.join(' · '):'Связь есть. Полная проверка перед разгоном.');
      $('trialReady').dataset.warn=issues.length?'yes':'no';
      $('startTrial').disabled=!!issues.length||!!current.active;
    }
    const pulse=$('pulseMode').value!=='timer', span=+$('pulseSpan').value;
    $('pulseOptions').hidden=!pulse;
    $('pulsePasses').disabled=!pulse;
    if(pulse){
      const n=+$('pulsePasses').value, step=+$('pulseStep').value, wait=(n-1)*step;
      const problems=[];
      if(span===1&&wait>456)problems.push('Сократите число проходов или шаг пакетов.');
      if(span>=30&&+$('autoMin').value*60<span)problems.push('Время опыта меньше периода накопления.');
      for(const w of wheels){
        const list=(w===1?state?.agents:state?.agents2)||[];
        const ready=list.filter(a=>a.live&&a.pulse).length;
        if(ready!==6)problems.push('К'+w+' · импульсы поддерживают '+ready+'/6 плат на связи. Нужна сборка с pulse=1.');
      }
      text('pulseHint',(span<30?'Ждём полные проходы всех 24 мест. ':'Сбор по общим часам. ')+
        'Выдача по очереди. Общий старт шести плат · '+n+' × 6 передач таблицы. '+
        (n>1?'Шаг '+step+' мс · серия '+wait+' мс при одном пакете. ':'')+'Следующая таблица собирается параллельно.');
      text('pulseReady',problems.join(' '));
      if(problems.length)$('startTrial').disabled=true;
    }
    $('timingRow').hidden=wheels.length===1;
    for(const w of [1,2]){
      const active=wheels.includes(w), on=active&&+$('field'+w).value!==0;
      $('levelRow'+w).hidden=!on;
      $('power'+w).disabled=!on;
      $('power'+w).required=on;
    }
  }
  $('autoForm').refreshReady=()=>{if(!prep&&($('autonomy').value==='island'||$('pulseMode').value!=='timer')&&!$('autoForm').busy)update();};
  if(!prep){
    $('pulseMode').onchange=()=>{
      const m=$('pulseMode').value;
      $('pulseDetails').open=m==='manual';
      if(m==='manual'||m==='timer')return;
      $('pulseSpan').value=m==='long'?'5':'1';
      $('pulseValues').value='all';
      $('pulsePasses').value=m==='control'?'1':'16';
      $('pulseStep').value='24';
    };
    $('pulseDetails').onchange=()=>{$('pulseMode').value='manual';};
  }
  $('autoForm').onchange=update;
  $('autoForm').oninput=summary;
  update();
  $('autoForm').onsubmit=async e=>{
    e.preventDefault();
    try{
      requireIdle();
      const wheels=selected(),body={action:prep?'prepare':'threshold',wheels,fields:{}};
      body.directions=directions(wheels);
      if(!prep){
        body.seconds=Number($('autoMin').value)*60;
        body.source=$('autoSource').value;
        if($('pulseMode').value!=='timer')body.pulse={span:+$('pulseSpan').value,passes:+$('pulsePasses').value,
          step:+$('pulseStep').value,unique:$('pulseValues').value==='unique'};
        body.autonomous=$('autonomy').value==='island';
        body.clock_source=body.autonomous?'rim':$('autoClock').value;
        if(body.autonomous)body.tach=Object.fromEntries(wheels.map(w=>[w,Number($('tach'+w).value)]));
        body.timing=wheels.length===2?$('autoTiming').value:'independent';
        body.fields=fields(wheels);
        for(const w of wheels)if(body.fields[w]&&!coilReady(w))throw Error('Нет связи с контроллером поля колеса '+w);
      }
      const form=$('autoForm');
      if(form.busy)return;
      form.busy=true;
      try{await command($('startTrial'),'station',body,'Задание принято. Ход работы появится на панели.');}
      finally{form.busy=false;if(details.open&&form===$('autoForm'))update();}
    }catch(err){error(err);}
  };
}
$('setupWheel').onclick=()=>openTrial(true);
$('experimentStart').onclick=()=>openTrial(false);

function passportButton(i,g,reverse=false){
  const b=$((reverse?'reversePassport':'passport')+i);
  if(!b)return;
  b.hidden=!g;
  if(!g)return;
  b.textContent='Паспорт '+(reverse?'−':'+')+' · '+(g.archive?'архив · ':'')+fmt(g.mean,1)+' мм   ↗';
  b.onclick=()=>showPassport(i,g);
}
function showPassport(i,g){
  const rows=g.rows, sign=(x,n=2)=>(x>0?'+':'')+fmt(x,n);
  const date=g.archive?g.date:new Date(g.updated*1000).toLocaleDateString('ru-RU');
  const gaps=rows.map(r=>r.gap), rad=rows.map(r=>r.radius);
  const scale=Math.min(2,18/Math.max(1,...rad.map(v=>Math.abs(v-g.mean))));
  const dots=rows.map((r,j)=>{
    const [x,y]=pt(r.angle,122+scale*(r.radius-g.mean)).split(' ');
    const [u,v]=pt(j*15,122).split(' ');
    return '<g data-place="'+r.place+'" tabindex="0" role="button" aria-label="Место '+r.place+'">'+
      '<line x1="'+u+'" y1="'+v+'" x2="'+x+'" y2="'+y+'" stroke="#829aaa"/>'+
      '<circle cx="'+u+'" cy="'+v+'" r="3" stroke="#8195a5" fill="white"/>'+
      '<circle cx="'+x+'" cy="'+y+'" r="5" fill="'+(r.applied?'#00746e':'#ad651c')+'"/>'+
      label(r.angle,157,r.place,11)+'</g>';
  }).join('');
  const bands=rows.map(r=>arc(r.angle+.6,r.angle+r.gap-.6,93,98,
    r.gap>15?'#db9354':'#72bcb6')).join('');
  const tr=rows.map(r=>'<tr data-place="'+r.place+'"><td>'+r.place+'</td><td>'+r.agent+' / '+r.channel+'</td><td>'+
    fmt(r.radius,1)+'</td><td>'+fmt(r.angle,1)+'</td><td>'+fmt(r.gap,2)+'</td><td>'+
    (r.applied?sign(r.correction):'—')+'</td></tr>').join('');
  modal('Геометрия · колесо '+i+' · '+(g.direction===-1?'обратное (−)':'прямое (+)'),'<p class="desc">'+esc(date)+' · '+g.steps+' ступеней · '+
    (g.archive?'Архивный расчёт. В прошивку не передаётся.':'Поправки для захвата · '+rows.filter(r=>r.applied).length+'/24')+
    '</p><div class="geoMap"><div><svg viewBox="0 0 360 360" text-anchor="middle" dominant-baseline="central">'+
    '<circle cx="180" cy="180" r="122" fill="none" stroke="#b9cbd6" stroke-dasharray="3 4"/>'+bands+dots+
    '<text x="180" y="154" font-size="12">Средний радиус</text><text x="180" y="180" font-size="22" font-weight="700">'+fmt(g.mean,1)+
    ' мм</text><text x="180" y="207" font-size="11">Шаг '+fmt(Math.min(...gaps),1)+'–'+fmt(Math.max(...gaps),1)+'°</text></svg>'+
    '<p class="desc">Пустые точки — шаг 15°. Цветные — оценка по XYZ. Оранжевая дуга — шаг больше 15°. Радиальные отклонения показаны в масштабе '+
    fmt(scale,1)+' ед./мм. Выберите место.</p></div><div><div id="geoInfo"></div><div class="geoTable"><table><thead><tr><th>№</th><th>Плата / кан.</th><th>R, мм</th><th>Угол°</th><th>Шаг°</th><th>Δφ°</th></tr></thead><tbody>'+
    tr+'</tbody></table></div></div></div>','map');
  const items=details.querySelectorAll('[data-place]');
  function select(p){
    const r=rows[p-1];
    for(const el of items)el.classList.toggle('chosen',+el.dataset.place===p);
    $('geoInfo').innerHTML='<b>Место '+p+' → '+(p%24+1)+' · '+fmt(r.gap,2)+'°</b><br>Радиус '+fmt(r.radius,2)+' мм · от среднего '+sign(r.radius-g.mean)+' мм<br>Шаг по средней окружности '+fmt(r.gap*g.mean*Math.PI/180,1)+' мм · разброс (MAD) '+fmt(r.mad,2)+'°<br>Смещение '+sign(r.bias,4)+' g · '+(r.applied?'поправка '+sign(r.correction)+'°':'фаза по сигналу');
    const box=details.querySelector('.geoTable'),row=box.querySelector('.chosen');
    box.scrollTop=row.offsetTop-box.clientHeight/2;
  }
  for(const el of items){
    el.onclick=()=>select(+el.dataset.place);
    el.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();el.onclick();}};
  }
  select(1);
}

function journalTime(t){
  return Number.isFinite(t)?new Date(t*1000).toLocaleString('ru-RU'):'—';
}
function journalDuration(v){
  if(!Number.isFinite(v))return '—';
  const n=Math.round(v);
  return Math.floor(n/60)+':'+String(n%60).padStart(2,'0');
}
function journalMode(e){
  return (e.wheels.length?driveLabels(e.wheels,e.directions)+' · ':'')+
    (e.autonomous?'Автономный обод':'С записью')+
    ({mixed:' · смесь',direct:' · прямые'}[e.source]||'');
}
function pulseRadioReport(p,data){
  const d=p.radio;
  if(!d)return '<p>Старый журнал содержит только суммарные счётчики. Номера повторов не сохранены.</p>';
  const total=d.passes*d.cycles, sum=k=>d.boards.reduce((s,b)=>s+(b[k]||0),0);
  const ratio=(n,den)=>den?fmt(n)+' / '+fmt(den)+' · '+fmt(n*100/den,1)+'%':'—';
  const tr=(tag,xs)=>'<tr>'+xs.map(x=>'<'+tag+'>'+esc(x)+'</'+tag+'>').join('')+'</tr>';
  const table=(head,rows)=>'<div class="jTable"><table><thead>'+tr('th',head)+'</thead><tbody>'+
    rows.map(row=>tr('td',row)).join('')+'</tbody></table></div>';
  const ids=d.agents.map(a=>'№'+a);
  const matrix=d.received.map((rx,i)=>[ids[i],...rx.map((n,j)=>i===j?'—':d.boards[j].queued?
    fmt(100*n/d.boards[j].queued,1)+'%':'—')]);
  const boardRows=d.boards.map((b,i)=>[ids[i],fmt(b.queued),fmt(b.ok),fmt(b.witnessed),fmt(b.to_all),fmt(b.full),
    fmt(b.requests),fmt(b.retries),fmt(b.drops)]);
  const why={queue:'Отказ очереди',expired:'Просрочено',rate:'Скорость радио',send:'Отказ драйвера',
    callback:'Ошибка передачи',unknown:'Нет однозначной отметки радио',late:'Опоздание'};
  const counts=Object.entries(why).map(([k,label])=>label+' '+fmt(d.failures[k]||0)).join(' · ');
  const events=d.events.length?'<details><summary>Диагностика по циклам · '+d.events.length+'</summary>'+
    d.events.map(([k,v])=>'<p><b>Цикл '+esc(k)+'</b> · '+esc(v)+'</p>').join('')+'</details>':
    '<p>Сбоев подготовки и отправки в подробных журналах нет.</p>';
  return '<h3>Синхронные повторы · шесть плат</h3>'+
    (d.incomplete?'<p class="jWarn">Без полной диагностики · '+fmt(d.incomplete)+' циклов. Они исключены из расчётов ниже.</p>':'')+
    '<div class="jGrid">'+data('Начали все шесть',fmt(d.started)+' / '+fmt(d.cycles))+
    data('Частичный старт',fmt(d.cycles-d.started-d.skipped))+data('Без старта',fmt(d.skipped))+
    data('Положительные ответы радио',fmt(sum('ok')))+
    data('Дошло хотя бы одному соседу',ratio(sum('witnessed'),sum('queued')))+
    data('Дошло всем пяти соседям',ratio(sum('to_all'),sum('queued')))+
    data('Общий номер в очереди у всех',ratio(d.joint_queue,total))+
    data('Каждого услышал хотя бы один сосед',ratio(d.joint_witnessed,total))+
    data('Приняли все пять соседей у каждого',ratio(d.joint_rx,total))+'</div>'+
    '<p>Сравниваем одинаковые номера повторов. Приём всех от всех в среднем за цикл · '+
    (d.cycles?fmt(d.joint_rx/d.cycles,2)+' из '+fmt(d.passes):'—')+'.</p>'+
    (sum('unknown')?'<p class="jWarn">Ответ драйвера не удалось связать с '+fmt(sum('unknown'))+
      ' повторами. Из них у соседей подтверждено '+fmt(sum('unknown_received'))+'. Матрица рассчитана по журналам приёма.</p>':'')+
    '<h3>Приём между платами</h3><p>Строка получает от столбца. Доля от поставленных в очередь повторов отправителя.</p>'+
    table(['Приём ↓',...ids],matrix)+
    table(['Плата','Очередь','Радио','У ≥1','У всех 5','Комплект','Запросы','Досылки','Сбросы RX'],boardRows)+
    '<p>Диагностика отправок по номерам повторов · '+esc(counts)+'</p>'+events;
}
function journalReport(e){
  const m=e.measurement, agents=e.journal.agents||{};
  const data=(title,value)=>'<div><small>'+esc(title)+'</small><b>'+esc(value)+'</b></div>';
  const rows=Object.entries(agents).map(([id,r])=>{
    const a=e.reports.find(x=>x.agents[id])?.agents[id];
    return '<tr>'+[id,fmt(a?.rows),fmt(a?.direct),fmt(r.confirmed)+' / '+fmt(e.plan.pulse?r.rounds:r.turns),r.deciC>-1000?fmt(r.deciC/10,1):'—'].map(x=>'<td>'+esc(x)+'</td>').join('')+'</tr>';
  });
  const radio=e.reports.map(r=>{
    const p=r.pulse, passes=e.plan.pulse?.passes;
    if(!p||!passes)return '';
    const count=p.records*passes;
    const metric=n=>count?fmt(n)+' / '+fmt(count)+' · '+fmt(n*100/count,1)+'%':'нет записей';
    return '<h3>Колесо '+esc(r.wheel)+' · переизлучение</h3><div class="jGrid">'+
      data('Общие циклы',fmt(p.cycles))+data('Журналы плат',fmt(p.records)+' / '+fmt(p.expected/passes))+
      data('Поставлено в очередь',metric(p.queued))+data('Комплекты на отдельных платах',metric(p.heard))+
      data('Циклы со всеми подтверждениями',fmt(p.complete))+'</div>'+
      '<p>Доли рассчитаны по полученным журналам. Один проход учитывается отдельно для каждой платы.</p>'+pulseRadioReport(p,data);
  });
  const reports=e.reports.map(r=>{
    const a=r.analysis;
    if(!a.complete)return '<p class="jWarn">К'+esc(r.wheel)+' · '+esc(r.state==='complete'?'Сводка в результатах ниже':'Нет полного анализа XYZ')+' '+esc(r.issues.join(', '))+'</p>';
    return '<h3>Колесо '+esc(r.wheel)+' · простые</h3><div class="jGrid">'+
      data('Выбрано',fmt(a.selected))+data('Различных',fmt(a.distinct))+data('Максимум',fmt(r.maximum))+
      data('Повторы',fmt(a.repeats)+' · '+fmt(a.repeat_pct,2)+'%')+
      data('Прямые',fmt(r.totals.direct)+' · '+fmt(a.direct_pct,2)+'%')+
      data('Соседи −1 / +1',fmt(r.totals.minus)+' / '+fmt(r.totals.plus))+'</div>'+
      '<p>Чаще всего · '+esc(r.top.map(([v,n])=>v+' × '+n).join(', ')||'—')+'</p>'+
      '<p>Интервалы с общим числом у шести плат · '+fmt(a.shared_intervals)+' · пустых '+fmt(a.empty_intervals)+'</p>'+
      '<p>'+esc(a.outliers==null?'Недостаточно данных для оценки выбросов':a.outliers.length?'Выбросы частоты в интервалах '+a.outliers.join(', '):'Выбросов частоты по правилу 6 MAD нет')+'</p>';
  });
  const settings=e.wheels.map(w=>{
    const field=e.plan.fields?.[w], tach=e.plan.tach?.[w];
    const rotation={1:' · прямое (+)','-1':' · обратное (−)'}[e.plan.directions?.[w]]||'';
    return 'К'+w+rotation+' · поле '+fieldLabel(field)+(tach?' · тахометр №'+tach:'')+
      (m.targets?.[w]?' · цель '+m.targets[w]+' об/мин':'')+(m.pwm?.[w]?' · ШИМ '+m.pwm[w]+'‰':'');
  });
  const pulse=e.plan.pulse;
  if(pulse)settings.push('Импульсы · '+pulse.span+(pulse.span>=30?' с':' об.')+' · '+pulse.passes+' проходов на плату · '+pulse.step+' мс · '+(pulse.unique?'только различные':'все вхождения'));
  const lines=xs=>xs.map(x=>'<p>'+esc(x)+'</p>').join('');
  return '<button id="journalBack">← Все опыты</button><h3>'+esc(journalTime(e.start))+' · '+esc(e.phase)+'</h3>'+
    '<p>'+esc(journalMode(e))+'</p>'+lines(settings)+
    '<div class="jGrid">'+data('Задано, мин:с',journalDuration(e.seconds))+data('Измерения, мин:с',journalDuration(e.elapsed))+
    data('Весь цикл, мин:с',journalDuration(e.finished?e.finished-e.start:null))+'</div>'+
    radio.join('')+reports.join('')+(rows.length?'<h3>Журналы плат</h3><div class="jTable"><table><thead><tr><th>№</th><th>XYZ</th><th>Прямые</th><th>Подтв.</th><th>Макс. °C</th></tr></thead><tbody>'+rows.join('')+'</tbody></table></div>':'')+
    (e.stop?'<h3>Причина остановки</h3><div class="jWarn">'+esc(stopLabel(e.stop))+'</div>':'')+
    (e.alerts.length?'<div class="jWarn">'+lines(e.alerts.filter(x=>x!==e.stop?.reason &&
      !(e.stop?.source==='unknown'&&x==='Остановлено оператором')))+'</div>':'')+
    (e.events?.length?'<details><summary>Журнал событий · '+e.events.length+'</summary>'+lines(e.events.map(stopLabel))+
      '<pre>'+esc(JSON.stringify(e.events,null,2))+'</pre></details>':'')+
    '<h3>Ход опыта</h3>'+lines(e.notes)+
    (e.original!==undefined&&e.original!==e.phase?'<p>Исходный статус · '+esc(e.original)+'</p>':'')+
    '<details><summary>Все параметры и счётчики</summary><pre>'+esc(JSON.stringify({id:e.id,plan:e.plan,measurement:m,journal:e.journal},null,2))+'</pre></details>';
}
async function openJournal(id){
  const ticket=++journalRequest;
  $('journal').hidden=false;
  $('journalButton').setAttribute('aria-expanded','true');
  text('journalBody','Загрузка…');
  try{
    const d=await api('experiments'+(id?'?id='+encodeURIComponent(id):''));
    if(ticket!==journalRequest)return;
    if(id){
      $('journalBody').innerHTML=journalReport(d);
      $('journalBack').onclick=()=>openJournal();
    }else{
      $('journalBody').innerHTML=d.items.map(e=>'<button class="jEntry" data-run="'+esc(e.id)+'"><b>'+esc(journalTime(e.start))+'</b><span>'+esc(journalMode(e))+'</span><span>Замер '+journalDuration(e.elapsed)+' / план '+journalDuration(e.seconds)+'</span><strong>'+esc(e.running?'В работе':e.phase)+' ›</strong></button>').join('')||'Пока нет записей';
      $('journalBody').querySelectorAll('[data-run]').forEach(b=>b.onclick=()=>openJournal(b.dataset.run));
    }
  }catch(err){if(ticket===journalRequest)text('journalBody',err.message);}
}
function closeJournal(){
  journalRequest++;
  $('journal').hidden=true;
  $('journalButton').setAttribute('aria-expanded','false');
}
$('journalButton').onclick=()=>$('journal').hidden?openJournal():closeJournal();
$('journalClose').onclick=closeJournal;
