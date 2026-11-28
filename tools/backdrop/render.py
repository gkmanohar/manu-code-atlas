import asyncio,sys,subprocess,time
from playwright.async_api import async_playwright
srv=subprocess.Popen([sys.executable,'-m','http.server','8790','-d','/tmp/room'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL); time.sleep(1)
async def main():
    async with async_playwright() as p:
        b=await p.chromium.launch(args=['--use-gl=angle','--use-angle=swiftshader','--enable-unsafe-swiftshader'])
        pg=await (await b.new_context(viewport={'width':2400,'height':1500})).new_page()
        pg.on('console',lambda m:print('console',m.text)); pg.on('pageerror',lambda e:print('err',e))
        for mode in ('dark','light'):
            await pg.goto(f'http://127.0.0.1:8790/index.html?mode={mode}')
            await pg.wait_for_function('window.done===true',timeout=120000)
            await pg.screenshot(path=f'/tmp/room/raw_{mode}.png')
        await b.close()
try: asyncio.run(main())
finally: srv.kill()
