import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {test} from 'node:test';
const {chromium}=await import(process.env.PLAYWRIGHT_JS||'playwright');
const origin='https://mint.fixture.invalid', broker='https://broker.fixture.invalid';
const target=broker+'/trade?mode=terminal';
const extract=`
import ast, html, json
from pathlib import Path
tree=ast.parse(Path("mint/web/oauth_app.py").read_text())
template=next(ast.literal_eval(a.value) for a in tree.body if isinstance(a, ast.Assign)
              and any(isinstance(t,ast.Name) and t.id=='_PLAT_PAGE' for t in a.targets))
dst="https://broker.fixture.invalid/trade?mode=terminal"
print(template.replace("@@DST@@",json.dumps(dst)).replace("@@HREF@@",html.escape(dst,quote=True)),end="")
`;
const body=execFileSync(process.env.PYTHON||'python3',['-c',extract],{encoding:'utf8'});
async function run(width, miniApp){
  const b=await chromium.launch(process.env.CHROME_BIN?{executablePath:process.env.CHROME_BIN}:{});
  try{
    const p=await b.newPage({viewport:{width,height:760},isMobile:true,hasTouch:true,serviceWorkers:'block'});
    let brokerRequests=0, popup=0;
    p.on('popup',()=>popup++);
    await p.addInitScript(mini=>{
      window.__opened=[]; window.__closed=0;
      window.Telegram={WebApp:{
        initData:mini?'synthetic-private-proof':'', platform:mini?'android':'unknown',
        ready(){},expand(){},
        openLink(u,o){window.__opened.push([u,o]);},
        close(){window.__closed++;}
      }};
    },miniApp);
    await p.route('**/*',async r=>{
      const u=new URL(r.request().url());
      if(u.origin===origin&&u.pathname==='/out/plat')return r.fulfill({contentType:'text/html',headers:{'Referrer-Policy':'no-referrer'},body});
      if(u.origin===origin && u.pathname==='/reg-app'){
        return r.fulfill({contentType:'text/html',body:'<h1>Sign in</h1>'});
      }
      if(u.origin===broker&&u.pathname==='/trade'){
        brokerRequests++;
        return r.fulfill({contentType:'text/html',body:'<!doctype html><h1>Trading terminal fixture</h1>'});
      }
      if(u.hostname==='telegram.org')return r.fulfill({contentType:'text/javascript',body:''});
      return r.abort();
    });
    await p.goto(origin+'/out/plat?u=42&h=fixture'+(miniApp?'#tgWebAppData=synthetic-private-proof&tgWebAppPlatform=android':''));
    return {p,b,state:()=>({brokerRequests,popup})};
  }catch(e){await b.close();throw e;}
}
for(const width of [320,390]){
  test(width+'px existing Mini App menu opens sign-in in the original window',async()=>{
    const {p,b,state}=await run(width,true);
    try{
      await p.waitForURL(origin+'/reg-app?entry=platform&m=1**',{timeout:3000});
      assert.equal(new URLSearchParams(new URL(p.url()).hash.slice(1)).get('tgWebAppData'),'synthetic-private-proof');
      assert.equal(await p.getByText('Sign in').isVisible(),true);
      assert.deepEqual(state(),{brokerRequests:0,popup:0});
    }finally{await b.close();}
  });
  test(width+'px outside a Mini App the page navigates straight to the terminal without launch data',async()=>{
    const {p,b,state}=await run(width,false);
    try{
      await p.waitForURL(target,{timeout:3000});
      assert.equal(new URL(p.url()).hash,'');
      assert.equal(state().brokerRequests,1);
      assert.equal(await p.getByText('Trading terminal fixture',{exact:true}).isVisible(),true);
    }finally{await b.close();}
  });
}
