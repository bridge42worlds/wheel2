// One portable file, with the same local Three.js used by the project documentation.
const fs=require('fs'),path=require('path');
const root=path.resolve(__dirname,'../..');
const read=p=>fs.readFileSync(path.join(root,p),'utf8');
const cells=JSON.parse(read('docs/marking-wheel1.json')).cells.map(row=>({
  id:row.confirmed_agent, a:row.bus_A, b:row.bus_B, pins:row.physical_channels
}));
if(cells.length!==6||cells.some(c=>[...c.pins].sort().join(',')!=='A68,A69,B68,B69'))throw Error('Invalid wheel 1 layout');
// The saved bridge assignment is the only rig setting exported to the offline viewer.
const swap=fs.existsSync(path.join(root,'data/rig.json'))?JSON.parse(read('data/rig.json').replace(/^\uFEFF/,'')).swap===true:true;
// Embed a curated set of project drawings, without the server or any network calls.
const assets={};
const embed=(type,data)=>'data:image/'+type+';base64,'+Buffer.from(data).toString('base64');
for(const id of ['wheel1_map','wiring_motors','wiring_wheel_coil','wiring_sensor_adxl355',
 'static_watch_flow','network','wiring_ina219_coil']){
 let svg=read('docs/img/'+id+'.svg');
 if(id==='wiring_motors'){
  // Retain the original circuit. Relabel the load on each bridge to match the saved swap.
  const wheel=n=>swap?3-Number(n):Number(n);
  svg=svg.replace(/>M([12])</g,(_,n)=>'>M'+wheel(n)+'<')
   .replace(/>колесо ([12])</g,(_,n)=>'>'+(n==='1'?'A':'B')+' · колесо '+wheel(n)+'<')
   .replace(/моста колеса ([12])/g,(_,n)=>'моста колеса '+wheel(n));
 }
 assets[id]=embed('svg+xml',svg);
}
assets.bmiBench=embed('png',fs.readFileSync(path.join(root,'docs/BMI160-4.png')));
// Only the component names from the BOM. Prices and order counts refer to older builds.
const names=read('docs/spec.md').split(/\r?\n/).filter(line=>line.startsWith('| ')).map(line=>line.split('|')[1].trim());
const refs={xiao:'Seeed XIAO ESP32-S3',witness:'Точный акселерометр ADXL355',alu:'Алюминиевый диск',
 copper:'Эмалированный медный провод',battery:'Аккумулятор 18650',box:'Бокс 2×18650',dc:'DC-DC LM2596 с вольтметром',
 cap:'Электролиты 470',motor:'Мотор-редуктор 36GP',bridge:'Мост DRV8871',shaft:'Опора вала',frame:'Фанера 12',diode:'Диоды Шоттки',ina:'Измеритель тока'};
const specs=Object.fromEntries(Object.entries(refs).map(([k,prefix])=>{
 const name=names.find(s=>s.startsWith(prefix));
 if(!name)throw Error('Missing spec.md row: '+prefix);
 return [k,name];
}));
const code=['model.js','drive.js','parts.js','inspector.js','view.js'].map(f=>read('tools/rig3d/'+f)).join('\n');
const html=read('tools/rig3d/view.html')
 .replace('/*DRAWINGS*/',()=> 'const drawings='+JSON.stringify(assets)+',specs='+JSON.stringify(specs).replaceAll('<','\\u003c')+';')
 .replace('/*SHEET*/',()=>read('tools/rig3d/sheet.css'))
 .replace('/*THREE*/',()=>read('docs/calc/lib/three.r128.min.js'))
 .replace('/*SCENE*/',()=> 'const cells='+JSON.stringify(cells)+',swappedBridges='+swap+';\n'+code);
fs.mkdirSync(path.join(root,'media/out'),{recursive:true});
fs.writeFileSync(path.join(root,'media/out/phase3-rig.html'),html);
