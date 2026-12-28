'use strict';
const staticAxes=(()=>{
  const id=k=>document.getElementById(k);
  const colors=['#0b746c','#7955af','#cf671c'];
  const palette=['#142e46','#007d74','#8054ae','#cd651d','#3177cb','#a12b50'];
  const labels=['A68','B68','A69','B69'];
  const axes=['X','Y','Z'];
  let mode='fft',rows=[],scale=1,focus=-1;
  const graph=(lines,big=false)=>{
    const w=big?800:104,h=big?150:46,b=mode==='fft'?h-2:h/2;
    const points=lines.map(([arr,color])=>{
      const path=arr.map((v,i)=>((w-2)*i/(arr.length-1)+1).toFixed(1)+','+
        (b-v*(b-2)/scale).toFixed(1)).join(' ');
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
    const data=all?rows.map((r,i)=>({...r,color:palette[i%palette.length]})).filter(r=>r.p):row?.p?[row]:[];
    const ticks=mode==='fft'?['0','15','30','45','60 Гц']:['−4','−3','−2','−1','0 с'];
    return '<div id="staticDetail"><p class="desc">'+(mode==='fft'?'Амплитуда · окно Ханна · шаг 0,25 Гц':'Отклонение от среднего · минимум и максимум за 31 мс')+
      ' · '+fmt(scale,3)+' мг на шкале</p>'+
      (all?data.map(r=>'<b class="traceKey" style="color:'+r.color+'">'+esc(r.name)+'</b>').join(''):'')+
      (data.length?axes.map((ax,i)=>'<div class="traceBig"><b>'+ax+'</b> '+(all?'':'среднее '+fmt(row.p.dc[i],6)+' g · RMS '+fmt(row.p.rms[i],3)+' мг · пик '+peak(row.p.fft[i]))+
        graph(data.map(r=>[r.p[mode][i],r.color||colors[i]]),true)+'<div class="traceTicks">'+ticks.map(v=>'<span>'+v+'</span>').join('')+'</div></div>').join(''):'<p>Нужны четыре непрерывные секунды данных.</p>')+
      '<small>Оси локальные. 1 мг = 0,001 g. Интервалы отсчитываются от последних данных каждой точки. У №8 своя шкала времени.</small></div>';
  }
  function render(s){
    const cells=s?.static_four||[];
    rows=[{name:'Центр · №8',key:'№8',p:s?.primary_axes}];
    const status=[];
    for(const cell of s?.cells||[]){
      if(cell.kind!=='bmi')continue;
      const c=cells.find(x=>x.agent===cell.agent);
      if(!c && cell.data)continue;
      const tag=cell.agent?'№'+cell.agent:'BMI160';
      status.push(tag+' · '+(!c?.live?'нет данных':c.mask.toString(2).replaceAll('0','').length+'/4 · '+(c.group?'метки №10':'без меток №10')+(c.lost?' · потеряно '+c.lost:'')));
      cell.names.forEach((name,i)=>rows.push({name,key:labels[i],p:c?.plots[i],
        missing:c?.live&&!(c.mask&(1<<i)),waiting:c?.live}));
    }
    scale=Math.max(.001,...rows.filter(r=>r.p).flatMap(r=>r.p[mode].map(arr=>Math.max(...arr.map(Math.abs)))));
    id('axesStatus').textContent=status.join(' · ');
    id('axesScale').textContent=(mode==='fft'?'0–60 Гц':'4 с · Δ')+' · '+fmt(scale,3)+' мг';
    id('axisRows').innerHTML=rows.map((r,n)=>'<button class="traceLine" data-row="'+n+'" title="'+esc(r.name)+'"><span>'+esc(r.name)+
      '<small>'+ (n?r.key+' · ':'')+(r.p?fmt(r.p.g,4)+' g'+(r.p.rails?' ⚠':''):r.missing?'нет связи':r.waiting?'сбор 4 с':'—')+'</small></span>'+
      axes.map((_,i)=>'<span class="traceCell">'+(r.p?graph([[r.p[mode][i],colors[i]]]):'—')+'</span>').join('')+'</button>').join('');
    if(id('staticDetail')&&details.open)id('staticDetail').outerHTML=detail();
  }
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
  return render;
})();
