"""Run with the server active and Chromium installed via Playwright or on PATH."""
from playwright.sync_api import sync_playwright
import os, json
from pathlib import Path

with sync_playwright() as pw:
    browser=pw.chromium.launch(executable_path=os.environ.get('BROWSER_PATH'),args=['--no-sandbox','--use-fake-device-for-media-stream','--use-fake-ui-for-media-stream'])
    page=browser.new_page(viewport={'width':1370,'height':960})
    errors=[]
    page.on('pageerror',lambda e:errors.append(str(e)))
    page.goto('http://127.0.0.1:8765/')
    page.screenshot(path='screen.png',full_page=True)
    page.set_viewport_size({'width':390,'height':880})
    assert page.evaluate('document.body.scrollWidth<=innerWidth')
    page.set_viewport_size({'width':1370,'height':960})
    page.clock.install()
    page.click('#start')
    for i in range(36):
        if page.locator('#choices button').count():
            page.locator('#choices button').first.click()
        page.clock.run_for(1000)
    assert page.locator('#rows tr').count()==6
    for key in ['csv','json']:
        with page.expect_download() as dl:
            page.click('#'+key)
        content=dl.value.path().read_text()
        if key=='json':
            data=json.loads(content)
            assert data['source']=='simulated' and data['events'][3]['answer']
        else:
            assert len(content.splitlines())==7
    page.click('#start')
    assert page.locator('#rows tr').count()==0
    print('Demo and exports passed',flush=True)
    page.close()
    page=browser.new_page()
    page.on('pageerror',lambda e:errors.append(str(e)))
    page.goto('http://127.0.0.1:8765/')
    page.click('#live');page.click('#start')
    assert page.locator('#grant').is_disabled()
    page.check('#agree');page.click('#grant')
    for _ in range(60):
        if page.evaluate('samples.length>15 && lastFace.count===0'): break
        page.wait_for_timeout(250)
    else: raise AssertionError(page.evaluate('[state,lastFace,errors]'))
    assert page.evaluate('samples.some(x=>Number.isFinite(x.audio))&&samples.every(x=>x.eye==null&&x.hr==null)')
    page.click('#erase')
    assert page.evaluate('samples.length===0&&streams.length===0&&socket===null&&ctx===null&&consented===null')
    print('Consent, fake audio/video, landmark missing, withdraw passed',flush=True)
    page.evaluate("""()=>{
        const test=(condition)=>{if(!condition)throw Error('signal test')};
        const data=Array.from({length:800},(_,i)=>[i*10,15000+2100*Math.sin(i*2*Math.PI/80),0,0,1]);
        test(estimate(data).hr===75);
        test(estimate(data.map(r=>[r[0],r[1],Math.sin(r[0]),0,1])).hr==null);
        test(estimate(data.slice(0,600)).hr==null);
        test(estimate(data.map(r=>[r[0],12000,0,0,1])).hr==null);
        test(estimate(data.map(r=>[r[0]*2,r[1],0,0,1])).hr==null);
        test(summarize([{hr:70}],60).avg.hr===null);
        test(delta(60,70)===-10 && delta(null,70)===null)
    }""")
    assert not errors,errors
    print('Signal checks passed',flush=True)
    browser.close()
