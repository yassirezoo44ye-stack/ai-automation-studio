"""Browser regression for the real Flow shell and a long failed SaaS project.

Run a local Vite server with VITE_API_URL empty, then:
  python scripts/check_workspace_scroll.py --url http://127.0.0.1:4177 --chromium /path/to/chromium
No requests go to production; auth/organization/project data are fixtures.
"""
import argparse
import json
from urllib.parse import urlparse
from playwright.sync_api import sync_playwright


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--url', default='http://127.0.0.1:4177')
    ap.add_argument('--chromium', required=True)
    args = ap.parse_args()
    origin = args.url.rstrip('/')
    assert urlparse(origin).hostname in {'127.0.0.1', 'localhost'}, 'Local preview only'
    now = '2026-01-01T00:00:00Z'
    project = {'id':'fixture-project','idea_text': 'مشروع اختبار طويل للتمرير في واجهة فلو. ' * 145,
               'phase':'FAILED','checkpoint':{'IDEA':{'category':'demo'},'BLUEPRINT':{'raw':'fixture'}},
               'app_builder_app_id':None,'flow_creation_id':None,'error_message':'Synthetic build failure',
               'started_at':now,'updated_at':now,'completed_at':None}
    org = {'id':'org-test','name':'Test organization','slug':'test','kind':'personal','plan':'free','created_at':now,'my_role':'owner'}
    user = {'id':'fixture-user','email':'fixture@example.test','name':'Fixture','email_verified':True,'avatar_url':None,'created_at':now}
    def intercept(route):
        url = route.request.url
        if not url.startswith(origin+'/'):
            return route.abort()
        path = urlparse(url).path
        if path == '/sw.js': return route.fulfill(status=404,body='')
        if not path.startswith('/api/'):
            return route.continue_()
        if path == '/api/auth/refresh': result={'access_token':'fixture-token','refresh_token':'fixture-refresh','sub_token':'fixture-sub'}
        elif path == '/api/auth/me': result=user
        elif path == '/api/orgs': result={'organizations':[org]}
        elif path == '/api/saas-factory/projects': result={'projects':[{k:v for k,v in project.items() if k != 'checkpoint'}]}
        elif path == '/api/saas-factory/projects/fixture-project': result=project
        elif path == '/api/projects': result=[{'id':f'project-{i}','name':f'مشروع تجريبي {i}','created_at':now} for i in range(5)]
        elif path == '/api/build/plan': result={'plan':{'name':'خطة تجريبية طويلة','description':'خطة للاختبار فقط','tech_stack':{'frontend':'React','backend':'FastAPI','database':'PostgreSQL'},'pages':[f'Page {i}' for i in range(8)],'database_tables':[f'table_{i}' for i in range(8)],'api_routes':[f'/api/demo/{i}' for i in range(8)],'agents':['A','B','C'],'workflows':['One','Two','Three'],'integrations':['X','Y','Z'],'estimated_files':30,'complexity':'complex'}}
        elif 'notifications' in path: result={'notifications':[],'unread_count':0,'total':0}
        else: result={}
        if route.request.method not in {'GET','HEAD'} and path not in {'/api/auth/refresh','/api/build/plan'}:
            return route.fulfill(status=403,json={'detail':'No writes in scroll test'})
        route.fulfill(status=200,json=result)
    def layout(page, selector='.page-enter'):
        return page.locator(selector).evaluate('(el) => ({height:el.clientHeight, scrollHeight:el.scrollHeight, scrollTop:el.scrollTop, overflow:getComputedStyle(el).overflowY})')
    def visible(page, selector):
        return page.locator(selector).evaluate('el=>{const r=el.getBoundingClientRect();return r.top>=0 && r.bottom<=innerHeight}')
    def movement(page, viewport, mobile, selector='.page-enter'):
        before=layout(page, selector)
        if mobile:
            cdp=page.context.new_cdp_session(page)
            x=viewport['width']//2; y=viewport['height']-90
            for _ in range(3):
                cdp.send('Input.dispatchTouchEvent',{'type':'touchStart','touchPoints':[{'x':x,'y':y}]})
                for dy in range(40,281,40):
                    cdp.send('Input.dispatchTouchEvent',{'type':'touchMove','touchPoints':[{'x':x,'y':y-dy}]})
                cdp.send('Input.dispatchTouchEvent',{'type':'touchEnd','touchPoints':[]})
                page.wait_for_timeout(150)
        else:
            page.mouse.move(viewport['width']//2, viewport['height']-90)
            page.mouse.wheel(0, 3200)
            page.wait_for_timeout(300)
        after=layout(page, selector)
        return before,after
    results=[]
    with sync_playwright() as pw:
        for label, viewport, mobile in [('desktop',{'width':1150,'height':640},False),('mobile',{'width':390,'height':720},True)]:
            browser=pw.chromium.launch(executable_path=args.chromium,args=['--no-sandbox','--no-zygote','--single-process'])
            context=browser.new_context(viewport=viewport,is_mobile=mobile,has_touch=mobile,locale='ar-AE',reduced_motion='reduce')
            context.route('**/*',intercept)
            context.add_init_script("if(window===window.top && location.origin.startsWith('http')){localStorage.setItem('flow_refresh_token','fixture-refresh');localStorage.setItem('flow-lang','ar')}")
            page=context.new_page();page.goto(origin+'/saas-factory');page.locator('.sf-history-item').first.wait_for(timeout=20000);page.locator('.sf-history-item').first.click()
            page.locator('.sf-pipeline__error').wait_for();before,after=movement(page,viewport,mobile)
            # The longer mobile text needs multiple swipes. A user scroll must move the container.
            changed=after['scrollTop']>before['scrollTop']
            if changed and not mobile:
                # The scroll region itself supports keyboard navigation.
                page.locator('.page-enter').focus(); page.keyboard.press('Home'); page.wait_for_timeout(250)
                assert layout(page)['scrollTop'] < after['scrollTop']
                page.keyboard.press('End'); page.wait_for_timeout(250)
                assert layout(page)['scrollTop'] > 0
            elif changed:
                # One extra swipe reveals the final action on a very long plan.
                movement(page,viewport,mobile)
            actions_visible=page.get_by_role('button',name='استأنف المسار').evaluate('el=>{const r=el.getBoundingClientRect();return r.top>=0 && r.bottom<=innerHeight}')
            results.append({'page':'saas-factory','viewport':label,'before':before,'after':after,'moved':changed,'resume_visible':actions_visible})
            print(json.dumps(results[-1],ensure_ascii=False),flush=True)
            if mobile:
                short={'width':390,'height':560};page.set_viewport_size(short)
                page.goto(origin+'/new-project');page.locator('.new-project__hint').wait_for()
                bv,av=movement(page,short,True)
                moved=av['scrollTop']>bv['scrollTop']; reachable=visible(page,'.new-project__hint')
                results.append({'page':'new-project','viewport':label,'moved':moved,'resume_visible':reachable})
                page.goto(origin+'/home');page.locator('.home-workspace__list').wait_for()
                bv,av=movement(page,short,True,'.home-workspace')
                results.append({'page':'home','viewport':label,'moved':av['scrollTop']>bv['scrollTop'],'resume_visible':visible(page,'.home-workspace__list li:last-child')})
                page.goto(origin+'/app-builder?new=1');page.get_by_role('textbox',name='صِف تطبيقك').fill('اختبار خطة مراجعة طويلة لتطبيق متابعة الطلبات')
                page.get_by_role('button',name='جهّز خطة البناء').click(); approve=page.get_by_role('button',name='وافق على الخطة وابدأ البناء');approve.wait_for()
                # The plan has its own bounded scroll area, unlike the SaaS page.
                plan=approve.evaluate_handle("el=>{let p=el.parentElement;while(p&&getComputedStyle(p).overflowY!=='auto')p=p.parentElement;return p}")
                before_plan=plan.evaluate('el=>el.scrollTop'); swipe_x=short['width']//2
                cdp=page.context.new_cdp_session(page)
                for _ in range(5):
                    cdp.send('Input.dispatchTouchEvent',{'type':'touchStart','touchPoints':[{'x':swipe_x,'y':short['height']-90}]})
                    for dy in range(40,281,40): cdp.send('Input.dispatchTouchEvent',{'type':'touchMove','touchPoints':[{'x':swipe_x,'y':short['height']-90-dy}]})
                    cdp.send('Input.dispatchTouchEvent',{'type':'touchEnd','touchPoints':[]}); page.wait_for_timeout(150)
                plan_moved=plan.evaluate('el=>el.scrollTop')>before_plan
                approve.focus();page.wait_for_timeout(150)
                results.append({'page':'app-builder review','viewport':label,'moved':plan_moved,'resume_visible':approve.evaluate('el=>{const r=el.getBoundingClientRect();return r.top>=0&&r.bottom<=innerHeight}')})
            context.close(); browser.close()
    print(json.dumps(results,ensure_ascii=False))
    assert all(r['moved'] and r['resume_visible'] for r in results), 'Scrolling cannot reach the resume action'


if __name__=='__main__': main()
