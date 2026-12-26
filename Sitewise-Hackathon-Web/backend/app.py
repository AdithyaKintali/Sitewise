"""Local four-role application. Public telephony uses backend.calls:app separately."""
import io, os, secrets, time, base64, re
import requests
from starlette.concurrency import run_in_threadpool
from . import operations
from fastapi import FastAPI, Request, Response, HTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from PIL import Image, ImageOps
from .operations import transaction, PEOPLE, person, require, snapshot, commit, record_access, today
from .assistant import invoke
from .management import export_report
from .voice import router as voice

app=FastAPI()
app.include_router(voice)

def session_cookie(request):
    tab=request.headers.get("x-sitewise-tab") or request.query_params.get("tab")
    if not tab:return "sitewise"
    require(re.fullmatch("[a-f0-9]{32}",tab),"Invalid tab.",400)
    return "sitewise_"+tab

def actor(request):
    token=request.cookies.get(session_cookie(request),"")
    require(demo_mode() or token.startswith("verified-"),"Please log in again.",401)
    with transaction() as (_,db):
        row=db.execute("select actor from sessions where id=? and expiry>?",(token,time.time())).fetchone()
    require(row,"Choose your workspace again.",401)
    return row[0]

@app.get("/api/accounts")
def accounts():
    return [person(k) for k in PEOPLE] if demo_mode() else []

@app.get("/api/roles")
def role_directory():
    return [dict(id=k,role=role,name=name) for k,(role,name) in PEOPLE.items()]

def demo_mode():
    return os.getenv("SITEWISE_AUTH","demo")=="demo"

class Credentials(BaseModel):
    email:str=Field(min_length=3,max_length=320)
    password:str=Field(min_length=1,max_length=1024)
    profile:str|None=None

def verified_account(credentials):
    url=os.getenv("SUPABASE_URL","").rstrip("/")
    key=os.getenv("SUPABASE_PUBLISHABLE_KEY")
    require(url.startswith("https://") and key,"Supabase login is unavailable.",503)
    try:
        response=requests.post(url+"/auth/v1/token",params={"grant_type":"password"},
            headers={"apikey":key},json=credentials.model_dump(exclude={"profile"}),timeout=(5,12),allow_redirects=False)
        require(response.status_code not in (400,401,403),"Check your email and password.",401)
        require(response.status_code==200,"Supabase login is unavailable.",503)
        user=response.json()["user"]
        account=user.get("app_metadata",{}).get("sitewise_account")
        require(user.get("email_confirmed_at") and isinstance(account,str) and account in PEOPLE,
                "Ask your administrator to link this account to Sitewise.",403)
        require(not credentials.profile or credentials.profile==account,"Choose your own profile or use Log in.",403)
        if os.getenv("SITEWISE_DATABASE_URL"):
            with operations.connection() as db:
                linked=db.execute("select 1 from profiles where account_id=? and auth_id=?",
                                  (account,user["id"])).fetchone()
                require(linked,"Ask your administrator to link this account to Sitewise.",403)
        return account
    except (requests.RequestException,ValueError,KeyError,TypeError,AttributeError):
        raise HTTPException(503,"Supabase login is unavailable.") from None

@app.post("/api/login")
async def password_login(body:Credentials,request:Request,response:Response):
    account=await run_in_threadpool(verified_account,body)
    return await start_session(account,request,response,verified=True)

@app.post("/api/login/{key}")
async def login(key:str,request:Request,response:Response):
    require(demo_mode(),"Use your email and password.",403)
    require(key in PEOPLE)
    return await start_session(key,request,response)

async def start_session(key,request,response,verified=False):
    cookie=session_cookie(request)
    token=("verified-" if verified else "")+secrets.token_urlsafe(32)
    with transaction() as (_,db):
        db.execute("delete from sessions where expiry<=?",(time.time(),))
        db.execute("delete from sessions where id=?",(request.cookies.get(cookie,""),))
        db.execute("insert into sessions values(?,?,?)",(token,key,time.time()+28800))
        record_access(db,key,"signin")
    response.set_cookie(cookie,token,httponly=True,samesite="strict",secure=request.url.scheme=="https",max_age=28800)
    return await invoke(key,"read_workspace")

@app.post("/api/logout")
def logout(request:Request,response:Response):
    with transaction() as (_,db):
        session=request.cookies.get(session_cookie(request),"")
        row=db.execute("select actor from sessions where id=?",(session,)).fetchone()
        if row:
            db.execute("delete from sessions where id=?",(session,))
            record_access(db,row[0],"signout")
    response.delete_cookie(session_cookie(request))
    return {"ok":True}

@app.get("/api/workspace")
async def workspace(request:Request):
    return await invoke(actor(request),"read_workspace")

@app.get("/api/reports/download")
def download_report(request:Request,project:str="",format:str="pdf"):
    require(format in ("pdf","csv"),"Choose PDF or CSV.")
    user=actor(request)
    with transaction() as (data,db):
        state=snapshot(data,user,db)
    content=export_report(state,project,format)
    filename=f"sitewise-{state['date']}-v{state['version']}.{format}"
    return Response(content,media_type="application/pdf" if format=="pdf" else "text/csv",
                    headers={"Content-Disposition":f'attachment; filename="{filename}"',"Cache-Control":"private, no-store"})

@app.get("/api/changes")
def changes(request:Request,version:int,activity:int=0,day:str="",payout_window:bool=False):
    """Poll only the revision counters. The full snapshot is fetched on change."""
    token=request.cookies.get(session_cookie(request),"")
    require(demo_mode() or token.startswith("verified-"),"Please log in again.",401)
    with operations.connection() as db:
        session=db.execute("select actor from sessions where id=? and expiry>?",
                           (token,time.time())).fetchone()
        require(session,"Choose your workspace again.",401)
        version_query="data->>'version'" if isinstance(db,operations.Postgres) else "json_extract(data, '$.version')"
        current=db.execute("select "+version_query+" from workspace where id=1").fetchone()
        changed=not current or int(current[0])!=version or day!=today()
        if PEOPLE[session[0]][0]=="Supervisor":
            changed=changed or payout_window!=operations.payout_window()
        if PEOPLE[session[0]][0]=="Admin":
            latest=db.execute("select coalesce(max(id),0) from access_log").fetchone()[0]
            changed=changed or latest!=activity
        return {"changed":changed}

class Action(BaseModel):
    action:str
    values:dict
    version:int

def photo(value):
    try:
        raw=base64.b64decode(value.split(",",1)[1],validate=True)
        require(len(raw)<=5000000,"Choose an image under 5 MB.")
        image=Image.open(io.BytesIO(raw))
        require(image.width*image.height<=20000000)
        image=ImageOps.exif_transpose(image)
        image.thumbnail((1600,1600))
        stream=io.BytesIO()
        image.convert("RGB").save(stream,"JPEG",quality=88)
        return stream.getvalue()
    except (ValueError,OSError,IndexError,AttributeError,Image.DecompressionBombError):
        raise HTTPException(422,"Choose a valid photo.") from None

@app.post("/api/action")
async def action(request:Request,body:Action):
    user=actor(request)
    values=body.values
    if body.action=="compare":
        return await invoke(user,"compare_proposals",project=values["project"])
    if body.action in ("checkin","complete"):
        require(values.get("photo"),"Attach a photo before submitting.")
        content=await run_in_threadpool(photo,values["photo"])
        values["photo"]=secrets.token_hex(16)
        values["source"]="chat"
        if body.action=="checkin":
            gps=values.get("gps")
            require(gps is None or isinstance(gps,dict) and all(isinstance(gps.get(k),(int,float)) for k in ("lat","lon","accuracy")),"Invalid location.")
        with transaction() as (data,db):
            commit(data,db,user,body.action,values,body.version)
            db.execute("insert into evidence values(?,?,?)",(values["photo"],"image/jpeg",content))
            return snapshot(data,user,db)
    return await invoke(user,"save_action",action=body.action,values=values,version=body.version)

@app.get("/api/evidence/{key}")
def evidence(key:str,request:Request):
    user=actor(request)
    with transaction() as (data,db):
        shifts=snapshot(data,user)["shifts"]
        require(any(key==s.get("photo") or key in s["photos"] for s in shifts),"Evidence unavailable.",403)
        row=db.execute("select mime,content from evidence where id=?",(key,)).fetchone()
        require(row,"Evidence unavailable.",404)
        return Response(bytes(row[1]),media_type=row[0],headers={"Cache-Control":"private, no-store"})

class Question(BaseModel):
    question:str=Field(min_length=1,max_length=600)
    project:str=""
    lang:str="en-IN"

@app.post("/api/chat")
async def chat(request:Request,body:Question):
    user=actor(request)
    result=await invoke(user,"ask_sitewise",web=True,**body.model_dump())
    if result.get("answer") and not result.get("draft"):
        with transaction() as (data,db):
            check_chat_site(data,user,body.project)
            db.execute("insert into chat_turns(actor,project,question,answer) values(?,?,?,?)",
                       (user,body.project,body.question,result["answer"]))
    return result

def check_chat_site(data,user,project):
    if project:
        operations.find(operations.visible(data,user),project)

@app.get("/api/chat/history")
def history(request:Request,project:str=""):
    user=actor(request)
    with transaction() as (data,db):
        check_chat_site(data,user,project)
        rows=db.execute("select question,answer from chat_turns where actor=? and project=? order by id desc limit 50",
                        (user,project)).fetchall()
    return [dict(text=text,own=own) for q,a in reversed(rows) for text,own in ((q,True),(a,False))]

if os.path.isdir("web/out"):
    app.mount("/",StaticFiles(directory="web/out",html=True))
