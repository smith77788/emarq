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
for(const width of [320,390])test(width+'px opens the terminal in the original Telegram WebView without forwarding initData',async()=>{
  const b=await chromium.launch(process.env.CHROME_BIN?{executablePath:process.env.CHROME_BIN}:{});
  try{
    const p=await b.newPage({viewport:{width,height:760},isMobile:true,hasTouch:true,serviceWorkers:'block'});
    let brokerRequests=0, popup=0, referrer=null;
    p.on('popup',()=>popup++);
    await p.addInitScript(sdk=>{
      window.Telegram={WebApp:{
        initData:'synthetic-private-proof',
        ready(){},expand(){},
        openLink(){sessionStorage.setItem('external',sdk);},
        close(){sessionStorage.setItem('closed',sdk);}
      }};
    },'called');
    await p.route('**/*',async r=>{
      const u=new URL(r.request().url());
      if(u.origin===origin&&u.pathname==='/out/plat')return r.fulfill({contentType:'text/html',headers:{'Referrer-Policy':'no-referrer'},body});
      if(u.origin===broker&&u.pathname==='/trade'){
        brokerRequests++; referrer=r.request().headers().referer||null;
        return r.fulfill({contentType:'text/html',body:'<!doctype html><h1>Trading terminal fixture</h1>'});
      }
      if(u.hostname==='telegram.org')return r.fulfill({contentType:'text/javascript',body:''});
      return r.abort();
    });
    const theme=encodeURIComponent('{"bg_color":"#000000"}');
    await p.goto(origin+'/out/plat?u=42&h=fixture#tgWebAppData=synthetic-private-proof&tgWebAppVersion=8.0&tgWebAppPlatform=ios&tgWebAppThemeParams='+theme+'&tgWebAppBotInline=1');
    await p.waitForURL(u=>u.href.startsWith(target),{timeout:3000});
    // Non-secret launch params reach the terminal so it runs in Telegram mode;
    // the signed launch data and unknown keys never do.
    assert.equal(new URL(p.url()).hash,'#tgWebAppVersion=8.0&tgWebAppPlatform=ios&tgWebAppThemeParams='+theme);
    assert.ok(!p.url().includes('synthetic-private-proof'));
    assert.equal(referrer,null);
    assert.equal(await p.getByText('Trading terminal fixture',{exact:true}).isVisible(),true);
    assert.equal(brokerRequests,1);
    assert.equal(popup,0);
    assert.equal(p.context().pages().length,1);
  }finally{await b.close();}
});
