// Local smoke test. Exercise actual screen-coordinate picks, not just the catalogue.
const path=require('node:path'),fs=require('node:fs'),assert=require('node:assert/strict');
const {pathToFileURL}=require('node:url');
const {chromium}=require(path.resolve('build/ui-test/node_modules/playwright-core'));
require('./build.cjs');
const saveDocs=process.argv.includes('--docs');
const layout=JSON.parse(fs.readFileSync('docs/marking-wheel1.json','utf8')).cells;
(async()=>{
 const browser=await chromium.launch({channel:'msedge',headless:true});
 try{
  const page=await browser.newPage({viewport:{width:1180,height:720},deviceScaleFactor:1.25});
  const issues=[];
  page.on('pageerror',e=>issues.push(e.message));
  page.on('request',r=>{if(/^https?:/.test(r.url()))issues.push(r.url())});
  page.setDefaultTimeout(4000);
  await page.goto(pathToFileURL(path.resolve('media/out/phase3-rig.html')).href);
  const frame=()=>page.evaluate(()=>new Promise(ok=>requestAnimationFrame(()=>requestAnimationFrame(()=>ok()))));
  const click=async s=>{await page.locator(s).click();await frame()};
  const snap=async name=>{
   if(process.env.SHOTS||(saveDocs&&name==='card-bmi')){
    fs.mkdirSync('build/rig3d',{recursive:true});
    await page.screenshot({path:'build/rig3d/'+name+'.jpg',scale:'css',quality:90});
   }
  };
  const expect=async key=>{
   const found=await page.locator('#sheet').getAttribute('data-part');
   assert.equal(await page.isVisible('#sheet'),true,'No card for '+key);
   assert.equal(found,key,'Expected '+key+', found '+found);
   await page.waitForFunction(()=>document.querySelector('.thumb img')?.naturalWidth);
  };
  const dismiss=async()=>{await page.keyboard.press('Escape');assert.equal(await page.isVisible('#sheet'),false)};
  const label=async key=>{
   const xy=await page.evaluate(k=>{
    const a=tagAreas.find(t=>t.key===k);return a?[a.x/W*innerWidth,a.y/Hpx*innerHeight]:null;
   },key);
   assert.ok(xy,'Missing label '+key);
   await page.mouse.click(...xy);await expect(key);
  };
  await frame();
  assert.deepEqual(issues,[]);
  console.log('Validated cards, component keys and drawings:',await page.evaluate(async()=>{
   const {cards,draw}=makeCatalogue(),bad=[];
   for(const [k,c] of cards){
    for(const id of c.related)if(!cards.has(id))bad.push(k+' → '+id);
    for(const id of c.figures)if(!draw.has(id))bad.push('diagram '+id);
    for(const id of c.items)if(!specs[id])bad.push('spec '+id);
   }
   scene.traverse(o=>{
    for(const id of [partOf(o),...(o.userData.owners||[])])if(id&&!cards.has(id))bad.push(id);
   });
   await Promise.all([...draw.values()].map(async d=>{
    const img=new Image();img.src=typeof d.image==='function'?d.image():d.image;
    try{await img.decode()}catch{bad.push(d.name)}
   }));
   if(bad.length)throw Error(bad.slice(0,6).join(','));
   return [cards.size,draw.size];
  }));
  for(const k of ['wheel1','wheel2','witness','mot']){await label(k);await dismiss()}
  await click('[data-p="7"]');
  await label('bridge1');await snap('card-motor');await click('.thumb');await snap('drawing-motor');
  await click('#grow');assert.equal(await page.textContent('#fitPage'),'150%');
  await page.keyboard.press('Escape');await dismiss();
  await click('[data-p="5"]');await click('#labels');
  for(let i=0;i<6;i++){
   await click('#cellRow button:nth-child('+(i+1)+')');
   for(let j=0;j<=4;j++){
    const n=4*i+j;
    const xy=await page.evaluate(([i,n,isBoard])=>{
     const q=project(isBoard?left.details.boards[n]:left.details.esp[i],[0,0,2]);
     return [q[0]/W*innerWidth,q[1]/Hpx*innerHeight];
    },[i,n,j<4]);
    await page.mouse.click(...xy);
    await expect(j<4?'sensor'+(n+1):'agent'+i);
    if(j<4){
     const text=await page.innerText('#paperTrail'), cell=layout[i];
     const pin=cell.physical_channels[j];
     assert.ok(text.includes('канал '+pin),'Wrong channel at place '+(n+1));
     assert.ok(text.includes('№'+cell.confirmed_agent),'Wrong agent at place '+(n+1));
     assert.ok(text.includes(cell['bus_'+pin[0]].replace('/',' / ')),'Wrong pins at place '+(n+1));
    }
    if(n===4&&j===0){
     await snap('card-bmi');
     await click('.thumb');await snap('drawing-bmi');await click('#closeFig');
     await click('[data-pic="bmiBench"]');await click('[data-pic="wheel1_map"]');
    }
    await dismiss();
   }
  }
  console.log('All 24 sensor meshes and 6 controller meshes matched their positions.');
  await click('#reset');await click('#library');await page.fill('#query','место 18');
  await page.locator('#paperTrail .choices button').first().click();await expect('sensor18');
  await click('#jumpPart');assert.equal(await page.evaluate(()=>selectedCell),4);
  assert.equal(await page.evaluate(()=>focusKey),'sensor18');
  await label('sensor18');await dismiss();
  await click('#reset');await click('#library');await page.fill('#query','D4/D1');
  assert.ok(await page.locator('#paperTrail .choices button').count()>0);
  await page.locator('#paperTrail .choices button').first().click();await click('#backPart');
  await dismiss();
  await page.setViewportSize({width:390,height:760});await frame();
  await label('wheel1');await snap('card-mobile');await click('.thumb');await click('#grow');await snap('drawing-mobile');
  await click('#closeFig');await dismiss();
  assert.deepEqual(issues,[]);console.log('Offline, search, navigation, zoom and mobile OK');
  if(saveDocs){
   // The documentation server and static export can use this verified snapshot without Node or Edge.
   fs.copyFileSync('media/out/phase3-rig.html','docs/calc/phase3-rig.html');
   fs.copyFileSync('build/rig3d/card-bmi.jpg','docs/img/phase3-inspector.jpg');
   console.log('Saved model and preview in docs/.');
  }
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
