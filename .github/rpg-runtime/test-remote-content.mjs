import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import vm from 'node:vm';
const path=process.argv[2];
let library;
globalThis.addToLibrary=value=>{library=value;};
globalThis.wasmFS$backends={};
globalThis.__wasmfs_fetch_get_file_url=()=>7;
globalThis._retrom_content_get_size=()=>5368709243;
const calls=[];
globalThis._retrom_content_read_bridge=(...args)=>{calls.push(args);return args[3];};
const errors={EROFS:69,EINVAL:28,ENOENT:44,ETIMEDOUT:73,EIO:29};
vm.runInThisContext((await readFile(path,'utf8')).replace(/\{\{\{ cDefs\.(\w+) \}\}\}/gu,(_,key)=>String(errors[key])));
await library._wasmfs_create_fetch_backend_js(1);const backend=wasmFS$backends[1];
assert.equal(await backend.getSize(1),5368709243);assert.equal(calls.length,0);
assert.equal(await backend.read(1,64,17*1024*1024,4294967327),17*1024*1024);
assert.equal(calls.length,68);assert.equal(calls[0][1],31);assert.equal(calls[0][2],1);
assert.ok(calls.every(call=>call.length===5 && call[3]===262144));
// A portion that waits for the network longer than the old 15-second read deadline does not fail the rest of the read.
calls.length=0;const now=performance.now;let clock=0;performance.now=()=>clock;
globalThis._retrom_content_read_bridge=(...args)=>{calls.push(args);clock+=20000;return args[3];};
assert.equal(await backend.read(1,0,3*262144,0),3*262144);assert.equal(calls.length,3);
performance.now=now;globalThis._retrom_content_read_bridge=(...args)=>{calls.push(args);return args[3];};
assert.equal(await backend.write(),-69);
assert.equal(await backend.read(1,0,-1,0),-28);
assert.equal(await backend.read(1,0,5,5368709241),2);
// Offsets with bit 31 set in the low 32-bit word (2 GiB..4 GiB and 6 GiB..8 GiB) pass unsigned parts.
calls.length=0;
const near4GiB=4229156017;
assert.equal(await backend.read(1,64,22,near4GiB),22);
assert.equal(calls.length,1);assert.equal(calls[0][1],near4GiB);assert.equal(calls[0][2],0);
// Simulate WASM32 EM_JS signed i32 marshalling against the actual startRead bridge body.
const bridgeCpp=await readFile(new URL('./content-io/retrom-content-bridge.cpp',import.meta.url),'utf8');
const emJsMatch=bridgeCpp.match(/EM_JS\(void,\s*startRead,\s*\([^)]*\),\s*\{([\s\S]*?)\n\}\);/);
assert.ok(emJsMatch,'startRead EM_JS body not found');
const startRead=new Function('task','fileId','low','high','length','destination',
  'Module','UTF8ToString','_retrom_content_finish','HEAPU8',emJsMatch[1]);
const readOffsets=[];
const finishes=[];
const heap=new Uint8Array(1024);
const fakeModule={retromContentBridge:{
  abi:'content-io-v1',
  contractSha256:'e1f59c8e5e6c1175444a09c0e8c8c4095a3be6d6c3d836a1c594e4f67f026e21',
  readIntoById:async (id,offset,bytes)=>{readOffsets.push({id,offset,len:bytes.length});bytes.fill(0x5a);return bytes.length;},
  reportFailure:()=>{},
}};
for (const expected of [near4GiB, 6442450961]) {
  const low=(expected % 4294967296) | 0, high=Math.floor(expected / 4294967296) | 0;
  assert.ok(low < 0,'regression requires bit 31 set in low word');
  startRead(1,1,low,high,22,64,fakeModule,()=>'file-1',(t,count,code)=>finishes.push({t,count,code}),heap);
}
await new Promise(resolve=>setTimeout(resolve,0));
assert.deepEqual(readOffsets,[{id:'file-1',offset:near4GiB,len:22},{id:'file-1',offset:6442450961,len:22}]);
assert.deepEqual(finishes,[{t:1,count:22,code:0},{t:1,count:22,code:0}]);
globalThis._retrom_content_read_bridge=()=>-11;
assert.equal(await backend.read(1,0,0,5368709243),-11);
console.log('Content capability segmentation: ok');
