const fs=require('fs'),path=require('path'),{pathToFileURL}=require('url');
const {chromium}=require(path.resolve('build/ui-test/node_modules/playwright-core'));
require('./build.cjs');
fs.mkdirSync('build/rig3d',{recursive:true});
(async()=>{
 const browser=await chromium.launch({channel:'msedge',headless:true});
 try{
 const page=await browser.newPage({viewport:{width:1280,height:720}});
 page.on('pageerror',e=>console.log('error',e.stack.slice(0,500)));
 page.on('console',m=>{if(m.type()==='error'||m.text().includes('GL_INVALID'))console.log(m.text().slice(0,160))});
 await page.goto(pathToFileURL(path.resolve('media/out/phase3-rig.html'))+'?film=1');
 const width=+(process.env.WIDTH||960);
 await page.evaluate(w=>window.resizeRig(w,w*9/16),width);
 const times=process.argv.slice(2).map(Number);
 for(const t of times){
  const start=Date.now();
  const s=await page.evaluate(t=>window.showFrame(t),t);
  fs.writeFileSync('build/rig3d/t'+t+'.jpg',Buffer.from(s,'base64'));
  console.log(t,Date.now()-start);
 }
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
