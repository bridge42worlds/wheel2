// Run with node tools/test_rim_field.js. No network, browser or controller.
const assert=require('node:assert/strict');
const fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const lib={};
vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../server/static/rim-field.js'),'utf8'),lib);
const {rimFieldPlane:fit,rimFieldAmplitude:amplitude}=lib;

// A vertical rim, a tilted sensor and a fixed bias. The stand turns about vertical.
function reading(yaw,roll){
  const h=24*Math.sin(yaw), z=-32, along=24*Math.cos(yaw);
  const x=h*Math.cos(roll)+z*Math.sin(roll), y=z*Math.cos(roll)-h*Math.sin(roll);
  return [17+.8*x-.6*along, -5+y, 9+.6*x+.8*along];
}
const samples=[0,1,2,3].map(i=>reading(.7,i*Math.PI/2));
for(const pp of [samples,samples.slice().reverse()]){
  const p=fit(pp);
  assert.ok(p);
  for(const yaw of [0,.3,1,Math.PI/2,Math.PI]){
    const expected=Math.hypot(24*Math.sin(yaw),32);
    for(const roll of [0,.01,.6,2,4]){
      assert.ok(Math.abs(amplitude(reading(yaw,roll),p)-expected)<1e-9);
    }
  }
}
assert.equal(fit(samples.slice(1)),null);
assert.equal(fit(Array(4).fill(samples[0])),null);
assert.equal(fit([samples[0],samples[2],samples[1],samples[3]]),null);
assert.equal(fit([[1,2,3],[2,3,4],[3,4,5],[4,5,6]]),null);
assert.equal(fit([samples[0],samples[1],samples[2],[0,NaN,0]]),null);
assert.equal(amplitude([3,4,-8],{center:[0,0,0],axis:[0,0,1]}),5);
console.log('PASS: both quarter-turn sequences, 50 poses, bias, invalid samples, manual axis');
