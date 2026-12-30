'use strict';
const staticAxes=(()=>{
  const id=k=>document.getElementById(k);
  const colors=['#0b746c','#7955af','#cf671c','#2c609d'];
  const palette=['#142e46','#007d74','#8054ae','#cd651d','#3177cb','#a12b50','#527015','#55607b','#913d92'];
  const hidden=new Set();
  const models={bmi:'BMI160',mpu:'MPU',icm:'ICM-42688-P'};
  const labels=['A68','B68','A69','B69'];
  const axes=['X','Y','Z','|a|'];
  let mode='fft',rows=[],scale=1,focus=-1;
  const graph=(lines,big=false,limit=scale)=>{
    const w=big?800:104,h=big?150:46,b=mode==='fft'?h-2:h/2;
    const points=lines.map(([arr,color])=>{
      const path=arr.map((v,i)=>((w-2)*i/(arr.length-1)+1).toFixed(1)+','+
        (b-v*(b-2)/limit).toFixed(1)).join(' ');
      return '<polyline fill="none" stroke="'+color+'" stroke-width="'+(big?1.5:1.4)+'" vector-effect="non-scaling-stroke" points="'+path+'"/>';
    });
    return '<svg viewBox="0 0 '+w+' '+h+'" preserveAspectRatio="none" aria-hidden="true">'+
      [0,.25,.5,.75,1].map(x=>'<path stroke="#dae4e9" d="M'+w*x+' 0V'+h+'"/>').join('')+
      '<path stroke="#a9bdc6" d="M0 '+b+'H'+w+'"/>'+points.join('')+'</svg>';
  };
  function peak(arr){
    const max=Math.max(...arr);
    return max>0?fmt(arr.indexOf(max)/4,2)+' Гц':'—';
  }
  function detail(){
    const row=rows[focus],all=focus<0;
    const traces=rows.map((r,i)=>({...r,i,color:palette[i%palette.length]}));
    const data=all?traces.filter(r=>r.p&&!hidden.has(r.i)):row?.p?[row]:[];
    const limit=Math.max(.001,...data.flatMap(r=>r.p[mode].map(a=>Math.max(...a.map(Math.abs)))));
    const ticks=mode==='fft'?['0','15','30','45','60 Гц']:['−4','−3','−2','−1','0 с'];
    return '<div id="staticDetail"><p class="desc">'+(mode==='fft'?'Амплитуда · окно Ханна · шаг 0,25 Гц':'Отклонение от среднего · минимум и максимум за 31 мс')+
      ' · '+fmt(limit,3)+' мг на шкале</p>'+
      (all?'<div class="tracePicker">'+traces.map(r=>'<label class="traceKey" style="color:'+r.color+'"><input type="checkbox" data-trace="'+r.i+'" '+(hidden.has(r.i)?'':'checked')+'>'+esc(r.name)+(r.p?'':' · —')+'</label>').join('')+'</div>':'')+
      (data.length?axes.map((ax,i)=>'<div class="traceBig"><b>'+ax+'</b> '+(all?'':'среднее '+fmt(row.p.dc[i],6)+' g · RMS '+fmt(row.p.rms[i],3)+' мг · пик '+peak(row.p.fft[i]))+
        graph(data.map(r=>[r.p[mode][i],r.color||colors[i]]),true,limit)+'<div class="traceTicks">'+ticks.map(v=>'<span>'+v+'</span>').join('')+'</div></div>').join(''):'<p>Выберите точки с четырьмя непрерывными секундами данных.</p>')+
      '<small>Оси локальные. 1 мг = 0,001 g. Общее окно 4 с по времени сервера. Сетевые задержки не позволяют точно сравнивать фазу.</small></div>';
  }
  function render(s){
    const cells=s?.static_four||[];
    rows=[{name:'Центр · №8',key:'№8',uid:'8.0',p:s?.primary_axes}];
    const status=[];
    for(const cell of s?.cells||[]){
      if(!models[cell.kind])continue;
      const c=cells.find(x=>x.kind===cell.kind&&x.agent===cell.agent);
      if(!c && cell.data)continue;
      const tag=models[cell.kind]+(cell.agent?' №'+cell.agent:'');
      status.push(tag+' · '+(!c?.live?'нет данных':c.mask.toString(2).replaceAll('0','').length+'/'+cell.names.length+' · '+(c.group?'метки №10':'без меток №10')+(c.lost?' · потеряно '+c.lost:'')));
      cell.names.forEach((name,i)=>{
        const chip=c?.chip?.[i],who=chip>>8;
        const model=cell.kind==='mpu'&&chip?(who===112?'MPU6500':'MPU6050'):models[cell.kind];
        const key=cell.kind==='bmi'?labels[i]:('AB'[i]+(chip?(chip&255).toString(16):''));
        rows.push({name,uid:cell.agent+'.'+i,key:key+' · '+model,p:c?.plots[i],missing:c?.live&&!(c.mask&(1<<i)),waiting:c?.live});
      });
    }
    scale=Math.max(.001,...rows.filter(r=>r.p).flatMap(r=>r.p[mode].map(arr=>Math.max(...arr.map(Math.abs)))));
    id('axesStatus').textContent=rows.filter(r=>r.p).length+' из '+rows.length+' с графиками · '+status.join(' · ');
    id('axesScale').textContent=(mode==='fft'?'0–60 Гц':'4 с · Δ')+' · '+fmt(scale,3)+' мг';
    id('axisRows').innerHTML=rows.map((r,n)=>'<button class="traceLine" data-row="'+n+'" title="'+esc(r.name)+'"><span>'+esc(r.name)+
      '<small>'+ (n?esc(r.key)+' · ':'')+(r.p?fmt(r.p.g,4)+' g'+(r.p.rails?' ⚠':''):r.missing?'нет связи':r.waiting?'сбор 4 с':'—')+'</small></span>'+
      axes.map((_,i)=>'<span class="traceCell">'+(r.p?graph([[r.p[mode][i],colors[i]]]):'—')+'</span>').join('')+'</button>').join('');
    if(id('staticDetail')&&details.open)id('staticDetail').outerHTML=detail();
  }
  document.addEventListener('change',e=>{
    if(!e.target.matches('#staticDetail [data-trace]'))return;
    const n=+e.target.dataset.trace;
    if(e.target.checked)hidden.delete(n);else hidden.add(n);
    id('staticDetail').outerHTML=detail();
    document.querySelector('#staticDetail [data-trace="'+n+'"]')?.focus({preventScroll:true});
  });
  id('axesModes').onclick=e=>{
    const key=e.target.dataset.mode;
    if(!key)return;
    mode=key;
    for(const b of id('axesModes').children)b.setAttribute('aria-pressed',String(b.dataset.mode===key));
    render(state);
  };
  id('axisRows').onclick=e=>{
    const btn=e.target.closest('[data-row]');
    if(!btn)return;
    focus=+btn.dataset.row;
    modal(rows[focus].name+' · '+rows[focus].key,detail(),'map');
  };
  id('axesAll').onclick=()=>{focus=-1;modal('Сравнение точек · XYZ',detail(),'map');};
  function histogram(a,count){
    if(!a)return '<div class="distBlank">Нет отсчётов</div>';
    const n=a.counts.length,step=a.width/n;
    const expected=a.sd>0?count*step/(a.sd*Math.sqrt(2*Math.PI)):0;
    const top=Math.max(1,expected,...a.counts);
    const bars=a.counts.map((v,i)=>{
      const h=82*v/top;
      return '<rect x="'+(300*i/n+.5)+'" y="'+(88-h)+'" width="'+(300/n-1)+'" height="'+h+'" fill="#409e95"><title>'+fmt(v)+' отсч.</title></rect>';
    });
    const bell=expected?Array.from({length:181},(_,i)=>{
      const z=(i/180-.5)*a.width/a.sd;
      return (300*i/180)+','+(88-82*expected*Math.exp(-.5*z*z)/top);
    }).join(' '):'';
    return '<svg viewBox="0 0 300 92" preserveAspectRatio="none" aria-label="Гистограмма и нормальная кривая"><path stroke="#c0d1da" d="M0 88H300 M150 0V88"/>'+
      bars.join('')+(bell?'<polyline points="'+bell+'" fill="none" stroke="#af441c" stroke-width="2.2" vector-effect="non-scaling-stroke"/>':'')+'</svg>'+
      '<div class="traceTicks"><span>'+fmt(a.mean-a.width/2,5)+'</span><span>'+fmt(a.mean+a.width/2,5)+' g</span></div>'+
      '<b>μ '+fmt(a.mean,6)+' g</b> · σ '+fmt(1000*a.sd,3)+' мг'+(a.sd?'':' · постоянный сигнал');
  }
  function distView(d,r){
    const p=d.points[r.uid];
    function column(item,title){
      return '<div><h3>'+title+'</h3><small>'+(!item?'Пока нет измерений':fmt(item.n)+' отсч.'+(item.partial?' · неполные данные':''))+'</small>'+
        axes.map((axis,i)=>'<div class="distBox"><strong>'+axis+'</strong>'+histogram(item?.axes[i],item?.n)+'</div>').join('')+'</div>';
    }
    const cumulative=d.start?'С начала · '+fmt(d.until-d.start,1)+' с':'С начала опыта';
    return '<div class="distCols">'+column(p,'Последние '+fmt(d.seconds,d.seconds<1?1:0)+' с')+column(p?.total,cumulative)+'</div>';
  }
  function trendView(d){
    const lines=[];
    rows.forEach((r,i)=>{
      const p=d.points[r.uid];
      if(!p||hidden.has(i))return;
      if(p.trend.some(Number.isFinite))lines.push([p.trend,i,false]);
      if(p.total?.trend.some(Number.isFinite))lines.push([p.total.trend,i,true]);
    });
    const vals=lines.flatMap(l=>l[0].filter(Number.isFinite));
    const legend='<div class="tracePicker">'+rows.map((r,i)=>'<label class="traceKey" style="color:'+palette[i%palette.length]+'"><input type="checkbox" data-norm="'+i+'" '+(hidden.has(i)?'':'checked')+'>'+esc(r.name)+'</label>').join('')+'</div>';
    if(!vals.length)return legend+'<p>Нет полных секунд для выбранных датчиков.</p>';
    const low=Math.min(...vals),high=Math.max(...vals),pad=Math.max(.00001,(high-low)*.08);
    const range=high-low+2*pad;
    const paths=lines.map(([series,n,total])=>{
      let path='',on=false;
      series.forEach((v,k)=>{
        if(!Number.isFinite(v)){on=false;return}
        const pt=(k*800/59).toFixed(2)+' '+(235-(v-low+pad)*230/range).toFixed(2);
        path+=(on?'L':'M')+pt+(on?'':'h.1');on=true;
      });
      return '<path d="'+path+'" fill="none" stroke="'+palette[n%palette.length]+'" stroke-width="'+(total?2.6:1.5)+'" vector-effect="non-scaling-stroke" '+(total?'stroke-dasharray="6 4"':'')+'/>';
    }).join('');
    return legend+'<div class="traceBig">'+fmt(high+pad,6)+' g<svg viewBox="0 0 800 240" preserveAspectRatio="none">'+
      '<path stroke="#d5e2e8" d="M0 120H800 M200 0V240 M400 0V240 M600 0V240"/>'+paths+'</svg>'+
      fmt(low-pad,6)+' g<div class="traceTicks"><span>−60 с</span><span>−45</span><span>−30</span><span>−15</span><span>сейчас</span></div></div>'+
      lines.filter(l=>!l[2]).map(([series,i])=>'<p>'+esc(rows[i].name)+' · '+fmt(series[59],6)+' g'+
        (d.points[rows[i].uid].total?.axes[3]?' · с начала '+fmt(d.points[rows[i].uid].total.axes[3].mean,6)+' g':'')+'</p>').join('');
  }
  function windowsView(hist){
    const options=rows.map((r,i)=>'<option value="'+i+'">'+esc(r.name+' · '+r.key)+'</option>').join('');
    modal(hist?'Распределения ускорения':'Модуль ускорения · |a|', (hist?
      '<div class="cols"><label>Датчик<select id="distSensor">'+options+'</select></label><label>Короткое окно<select id="distDuration"><option value="0.5">0,5 с</option><option value="1" selected>1 с</option><option value="2">2 с</option><option value="5">5 с</option><option value="10">10 с</option></select></label></div>'+
      '<p class="desc">Столбцы — отсчёты. Оранжевая линия — нормальная кривая с теми же μ и σ. Шкалы подбираются отдельно. 1 мг = 0,001 g.</p>':
      '<p class="desc">Сплошная линия — среднее |a| за секунду, пунктир — с начала измерений. Пропуски оставлены пустыми.</p>')+
      '<div class="line"><small id="distStamp"></small><button id="distPause">Пауза</button></div><div id="distPlot"></div>','map');
    const host=id('distPlot'),stamp=id('distStamp'),pause=id('distPause');
    let loading=false,paused=false,last;
    function draw(d){
      stamp.textContent=new Date(d.end*1000).toLocaleTimeString('ru-RU')+(d.start?' · накоплено '+fmt(d.until-d.start,1)+' с':' · нет текущего опыта');
      host.innerHTML=hist?distView(d,rows[+id('distSensor').value]||{}):trendView(d);
    }
    async function tick(){
      if(!host.isConnected||!details.open){clearInterval(timer);return}
      if(loading||paused)return;
      const query=()=>hist?'?seconds='+id('distDuration').value+'&point='+encodeURIComponent(rows[+id('distSensor').value]?.uid||'none'):'';
      const key=query();loading=true;
      try{
        const d=await api('static-windows'+key);
        if(host.isConnected&&details.open&&!paused&&key===query()){last=d;draw(d)}
      }catch(e){stamp.textContent='Нет свежих данных · '+e.message}
      finally{loading=false}
    }
    function resume(){paused=false;pause.textContent='Пауза';tick()}
    pause.onclick=()=>{if(paused)resume();else{paused=true;pause.textContent='Продолжить'}};
    if(hist)id('distSensor').onchange=id('distDuration').onchange=resume;
    host.onchange=e=>{
      if(!e.target.matches('[data-norm]'))return;
      const i=+e.target.dataset.norm;
      if(e.target.checked)hidden.delete(i);else hidden.add(i);
      if(last)draw(last);
    };
    const timer=setInterval(tick,500);tick();
  }
  id('normHistory').onclick=()=>windowsView(false);
  id('histograms').onclick=()=>windowsView(true);
  return render;
})();
