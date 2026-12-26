"""Sitewise v2. Each write is validated and committed against one workspace revision."""
from contextlib import closing, contextmanager
from datetime import datetime, timezone, timedelta, date
import json, os, sqlite3, secrets, math
from decimal import Decimal, InvalidOperation
from fastapi import HTTPException
from dotenv import load_dotenv
from .inventory import UNITS, stock, batches
from .reports import schedule

load_dotenv(encoding="utf-8-sig")
DB = os.getenv("SITEWISE_V2_DB","data/sitewise-v2.db")
IST = timezone(timedelta(hours=5,minutes=30))
def now():
    return datetime.now(IST)
def today():
    return now().date().isoformat()

def payout_window():
    return now().hour>=17

def require(valid, message="Check the entered details.", code=422):
    if not valid:
        raise HTTPException(code,message)

def text(value):
    require(isinstance(value,str) and 0<len(value.strip())<=300)
    return value.strip()

def integer(value, low=1, high=100000000):
    require(str(value).isascii() and str(value).isdigit() and len(str(value))<=10)
    num=int(value)
    require(low<=num<=high)
    return num

def day(value):
    try:
        return date.fromisoformat(value).isoformat()
    except (TypeError,ValueError):
        raise HTTPException(422,"Choose a valid date.")

def cash(amount):
    return round(amount,2)

def payment_amount(value,maximum):
    try:
        amount=Decimal(str(value))
        require(amount.is_finite() and 0<amount<=Decimal(str(maximum)) and amount==amount.quantize(Decimal(".01")),"Check the payout amount.")
        return float(amount) if amount%1 else int(amount)
    except InvalidOperation:
        raise HTTPException(422,"Check the payout amount.") from None

def find(rows, key):
    result=next((row for row in rows if row["id"]==key),None)
    require(result is not None,"Record unavailable.",403)
    return result

def add(rows, **values):
    record=dict(id=secrets.token_hex(8), **values)
    rows.append(record)
    return record

PEOPLE = {
    "admin":("Admin","Priya Shah"), "patel":("Contractor","Patel Works"),
    "mehta":("Contractor","Mehta Build"), "shah":("Contractor","Shah Civil"),
    "asha":("Supervisor","Asha Rao"), "vikram":("Supervisor","Vikram Singh"),
    "ravi":("Majdoor","Ravi"), "neha":("Majdoor","Neha"), "vijay":("Majdoor","Vijay"),
    "arjun":("Majdoor","Arjun"), "kiran":("Majdoor","Kiran"), "imran":("Majdoor","Imran")
}
def person(key):
    role,name=PEOPLE[key]
    return dict(id=key,role=role,name=name,skill="Mason" if role=="Majdoor" else "")

def worker_profile(data,key):
    profile=data.get("workforce",{}).get(key,{})
    return dict(skills=profile.get("skills",["Mason"]),daily_wage=profile.get("daily_wage"),
                available=profile.get("available",True),available_from=profile.get("available_from",""),
                available_until=profile.get("available_until",""))

def available_on(profile,date_key):
    return profile["available"] and (not profile["available_from"] or date_key>=profile["available_from"]) and (
        not profile["available_until"] or date_key<=profile["available_until"])

def worker_details(data,key):
    row=person(key)
    if row["role"]=="Majdoor":
        row.update(worker_profile(data,key))
        row["skill"]=", ".join(row["skills"])
        row["busy_dates"]=sorted({s["date"] for s in data["shifts"] if s["worker"]==key and s["date"]>=today()})
    return row

def update_profile(data,v):
    worker=v.get("worker")
    require(worker in PEOPLE and PEOPLE[worker][0]=="Majdoor","Choose a worker.")
    skills=v.get("skills")
    require(isinstance(skills,list) and 1<=len(skills)<=12,"Add at least one skill.")
    skills=list(dict.fromkeys(text(s) for s in skills))
    start=day(v["available_from"]) if v.get("available_from") else ""
    end=day(v["available_until"]) if v.get("available_until") else ""
    require(not start or not end or start<=end,"Check availability dates.")
    require(isinstance(v.get("available"),bool),"Choose availability.")
    profile=dict(skills=skills,available=v["available"],available_from=start,available_until=end,
                 daily_wage=integer(v["daily_wage"]) if v.get("daily_wage") else None)
    tasks={t["id"]:t for t in data["tasks"]}
    for s in data["shifts"]:
        if s["worker"]==worker and s["date"]>=today() and s["status"]=="Reserved":
            require(available_on(profile,s["date"]) and tasks[s["task"]]["skill"].casefold() in {x.casefold() for x in skills},
                    "This conflicts with a reserved shift. Reassign it first.")
    v["previous"]=worker_profile(data,worker)
    v["revised"]=profile
    data.setdefault("workforce",{})[worker]=profile
    return ""

def allocate(data,project,task,v):
    start=day(v.get("start") or today())
    end=day(v.get("end") or start)
    require(today()<=start<=end and task["start"]<=start and end<=task["end"],"Choose today or later within the task dates.")
    workers=v.get("team",[v.get("worker")])
    require(isinstance(workers,list) and workers and all(isinstance(w,str) and w in PEOPLE and PEOPLE[w][0]=="Majdoor" for w in workers),"Choose a team.")
    require(len(set(workers))==len(workers),"Select each worker once.")
    dates=[(date.fromisoformat(start)+timedelta(days=i)).isoformat() for i in range((date.fromisoformat(end)-date.fromisoformat(start)).days+1)]
    existing={(s["worker"],s["date"]) for s in data["shifts"]}
    for worker in workers:
        profile=worker_profile(data,worker)
        name=PEOPLE[worker][1]
        require(task["skill"].casefold() in {s.casefold() for s in profile["skills"]},name+" does not match the required skill.")
        require(available_on(profile,start) and available_on(profile,end),name+" is unavailable for these dates.")
        require(not any((worker,d) in existing for d in dates),name+" already has a shift in this date range.")
    for worker in workers:
        profile=worker_profile(data,worker)
        basis=task.get("basis","Per unit")
        rate=profile["daily_wage"] or task["rate"] if basis=="Per day" else task["rate"]
        for d in dates:
            add(data["shifts"],project=project,worker=worker,date=d,task=task["id"],status="Reserved",
                rate=rate,basis=basis,daily_wage=rate if basis=="Per day" else profile["daily_wage"],
                overtime_hours=0,earned=0,paid=0,quantity=0,accepted=0,photos=[],receipt=None)
    v.update(team=workers,start=start,end=end)

def seed():
    project=dict(id="river",name="Riverside Heights",scope="Brickwork and finishing",site="Block A",days=45,
                 budget=480000,seed=120000,award=None,supervisor=None,status="Open",lat=23.0225,lon=72.5714)
    bids=[dict(id=key,project="river",contractor=key,amount=amount,days=days,note="Full scope")
          for key,amount,days in [("patel",480000,45),("mehta",460000,55),("shah",495000,42)]]
    return dict(version=0,projects=[project],bids=bids,tasks=[],shifts=[],ledger=[],updates=[],reports=[],audit=[],advice={})

class Postgres:
    """Use the same parameterized queries on both stores."""
    def __init__(self, connection):
        self.connection=connection

    def execute(self, sql, params=()):
        cursor=self.connection.cursor()
        cursor.execute(sql.replace("?", "%s"), params)
        return cursor

@contextmanager
def connection():
    url=os.getenv("SITEWISE_DATABASE_URL")
    if url:
        import psycopg2
        with closing(psycopg2.connect(url,connect_timeout=8)) as conn,conn:
            db=Postgres(conn)
            db.execute("set local search_path = sitewise, pg_catalog")
            yield db
    else:
        require(os.getenv("SITEWISE_STORAGE")!="supabase","Supabase database connection is missing.",503)
        with closing(sqlite3.connect(DB,timeout=10)) as db,db:
            yield db

@contextmanager
def transaction():
    with connection() as db:
        if isinstance(db,Postgres):
            # Serialize the initial seed and all subsequent workspace writes.
            db.execute("lock table workspace in share row exclusive mode")
            row=db.execute("select data::text from workspace where id=1").fetchone()
        else:
            row=sqlite_workspace(db)
        data=json.loads(row[0]) if row else seed()
        version=data["version"]
        yield data,db
        if not row or version!=data["version"]:
            db.execute("insert into workspace(id,data) values(1,?) on conflict(id) do update set data=excluded.data",(json.dumps(data),))

def sqlite_workspace(db):
        db.execute("begin immediate")
        db.execute("create table if not exists workspace(id integer primary key, data text)")
        db.execute("create table if not exists evidence(id text primary key, mime text, content blob)")
        db.execute("create table if not exists sessions(id text primary key, actor text, expiry real)")
        db.execute("create table if not exists access_log(id integer primary key, actor text, event text, time text)")
        db.execute("create table if not exists calls(id text primary key, actor text, phone text, expiry real, draft text)")
        db.execute("create table if not exists chat_turns(id integer primary key, actor text, project text, question text, answer text)")
        return db.execute("select data from workspace where id=1").fetchone()

def visible(data, actor):
    role=PEOPLE[actor][0]
    return [p for p in data["projects"] if role=="Admin" or
            (role=="Contractor" and (p["status"]=="Open" or p["award"]==actor)) or
            (role=="Supervisor" and p["supervisor"]==actor) or
            (role=="Majdoor" and any(s["project"]==p["id"] and s["worker"]==actor for s in data["shifts"]))]

def wage(shift):
    base=shift["rate"] if shift.get("basis")=="Per day" else shift["accepted"]*shift["rate"]
    return cash(base+overtime_pay(shift))

def overtime_pay(shift):
    daily=shift["rate"] if shift.get("basis")=="Per day" else shift.get("daily_wage") or 0
    return cash(daily*shift.get("overtime_hours",0)/8)

def totals(data,project):
    entries=[r for r in data["ledger"] if r["project"]==project["id"]]
    def amount(kind):
        return cash(sum(r["amount"] for r in entries if r["kind"]==kind))
    shifts=[s for s in data["shifts"] if s["project"]==project["id"]]
    labour=cash(sum(s["earned"] for s in shifts))
    material=sum(r.get("cost",0) for r in entries if r["kind"]=="Use")
    expense=amount("Expense")+material
    released=amount("Release")
    paid=cash(amount("Payout")-amount("Payout reversal"))
    received=amount("Seed")+amount("Funding")
    return dict(received=received,released=released,paid=paid,labour=labour,expense=expense,material=material,
                spent=cash(labour+expense),balance=cash(project["budget"]-labour-expense),
                available=cash(received-released-expense),pending=cash(labour-paid),
                today=sum(s["earned"] for s in shifts if s["date"]==today())+
                sum(r["amount"] if r["kind"]=="Expense" else r.get("cost",0) for r in entries if r["date"]==today()),
                cement=stock(entries)[0]["remaining"])

def project_progress(data,project):
    tasks=[t for t in data["tasks"] if t["project"]==project["id"]]
    current=now().date()
    rows=[dict(t,**schedule(t,current)) for t in tasks]
    def average(field):
        return round(sum(t[field] for t in rows)/len(rows),1) if rows else None
    return dict(planned=average("planned"),actual=average("progress"),
                delayed=sum(t["status"] in ("Behind plan","Overdue") for t in rows),
                overdue=sum(t["status"]=="Overdue" for t in rows))

def site_stock(data,key):
    return stock([r for r in data["ledger"] if r["project"]==key])

def central_stock(data):
    return stock([r for r in data["ledger"] if r["project"]=="" or r["kind"]=="Allocate"],central=True)

def movement(data,actor,key,v):
    kind=v["kind"]
    require(kind in ("Receive","Allocate","Use"),"Choose a stock movement.")
    item=v.get("item","Cement")
    require(item in UNITS and v.get("unit",UNITS[item])==UNITS[item],"Check the material and unit.")
    amount=integer(v["amount"])
    ref=text(v["ref"])
    require(not any(r["ref"]==ref for r in data["ledger"]),"Reference already recorded.")
    row=dict(kind=kind,item=item,unit=UNITS[item],amount=amount,ref=ref,date=today(),actor=actor,project=key)
    if kind=="Receive":
        if not key or v.get("price"):row["price"]=integer(v["price"])
    else:
        central=kind=="Allocate"
        if central:
            source=[r for r in data["ledger"] if r["project"]=="" or r["kind"]=="Allocate"]
        else:
            source=[r for r in data["ledger"] if r["project"]==key]
        portions=list(batches(source,item,amount,central))
        require(sum(b["amount"] for b in portions)==amount,"Insufficient "+item.lower()+" stock.")
        if central:
            row["batches"]=portions
        else:
            cost=0
            for batch in portions:
                price=batch["price"] or v.get("price")
                require(price,"Enter a unit price for unpriced stock.")
                cost+=batch["amount"]*integer(price)
            financial=totals(data,find(data["projects"],key))
            require(cost<=financial["available"] and cost<=financial["balance"],"Insufficient funds for material use.")
            row["cost"]=cost
    v.update(item=item,unit=UNITS[item],amount=amount)
    add(data["ledger"],**row)

def daily_report(data,project):
    key=project["id"]
    current=[s for s in data["shifts"] if s["project"]==key and s["date"]==today()]
    tasks=[t for t in data["tasks"] if t["project"]==key]
    financial=totals(data,project)
    return dict(date=today(),project=key,
        present=sum(s["status"] not in ("Absent","Reserved","Check-in pending") for s in current),
        absent=sum(s["status"]=="Absent" for s in current),
        pending=sum(s["status"] in ("Reserved","Check-in pending","Submitted","Reviewed","Assigned") for s in current),
        units=sum(s["accepted"] for s in current),spending=financial["today"],due=financial["pending"],cement=financial["cement"],
        shifts=[s.copy() for s in current],totals=financial,progress=[t.copy() for t in tasks],
        stock=site_stock(data,key),schedule=project_progress(data,project))

def closeout(data,project):
    key=project["id"]
    latest=next((r for r in reversed(data["reports"]) if r["project"]==key and r["date"]==today()),None)
    report=daily_report(data,project)
    issues=[]
    for s in data["shifts"]:
        if s["project"]!=key:continue
        if s["date"]>today():continue
        if s.get("receipt") in ("Awaiting receipt","Disputed"):kind=s["receipt"]
        elif s["status"] in ("Reserved","Check-in pending","Released","Submitted","Reviewed","Verified","Present","Assigned","Returned"):kind=s["status"]
        else:continue
        issues.append(dict(shift=s["id"],kind=kind))
    return dict(issues=issues,revision=latest["revision"] if latest else 0,
                stale=bool(latest and any(latest.get(k)!=v for k,v in report.items() if k in latest)))

def record_access(db,actor,event):
    db.execute("insert into access_log(actor,event,time) values(?,?,?)",
               (actor,event,now().isoformat(timespec="seconds")))

def admin_access(db):
    """Activity is independent of business revisions. A login cannot invalidate an open form."""
    log = [dict(id=i, actor=actor, action=event, time=stamp)
           for i,actor,event,stamp in db.execute(
               "select id,actor,event,time from access_log order by id desc")]
    online = [row[0] for row in db.execute(
        "select distinct actor from sessions where expiry>?",(now().timestamp(),))]
    return dict(events=log,online=online,revision=log[0]["id"] if log else 0)

def snapshot(data,actor,db=None):
    role=PEOPLE[actor][0]
    projects=visible(data,actor)
    ids={p["id"] for p in projects}
    active={p["id"] for p in projects if p["status"]!="Open"}
    def scoped(key):
        return [r for r in data[key] if r["project"] in active]
    shifts=[s for s in scoped("shifts") if role!="Majdoor" or s["worker"]==actor]
    tasks=[t for t in scoped("tasks") if role!="Majdoor" or any(s["task"]==t["id"] for s in shifts)]
    output=dict(user=person(actor),date=today(),version=data["version"],phone=os.getenv("SITEWISE_PHONE_NUMBER",""),
                shifts=shifts,tasks=tasks,projects=[],people=[],bids=[],ledger=[],reports=[],updates=[],audit=[],advice={})
    if role=="Supervisor":output["payout_window"]=payout_window()
    if role in ("Admin","Supervisor"):
        output["workforce"]=[worker_details(data,k) for k in PEOPLE if PEOPLE[k][0]=="Majdoor"]
    if role=="Admin":
        output["central_stock"]=central_stock(data)
        output["store_receipts"]=[r for r in data["ledger"] if r["project"]==""]
    if role!="Majdoor":
        output["tasks"]=[dict(t,**schedule(t,now().date())) for t in tasks]
    for p in projects:
        row=p.copy()
        if role=="Majdoor":
            row={k:p[k] for k in ("id","name","site","supervisor","status")}
        elif p["id"] in active:
            row["totals"]=totals(data,p)
            row["stock"]=site_stock(data,p["id"])
            row["schedule"]=project_progress(data,p)
            if p["status"]=="Active":row["closeout"]=closeout(data,p)
        elif role!="Admin":
            row.pop("seed")
        output["projects"].append(row)
    if role=="Majdoor":
        output["people"]=[person(k) for k in {actor,*[p["supervisor"] for p in projects],*[s.get("paid_by") for s in shifts]} if k]
        return output
    if role in ("Admin","Contractor"):
        output["bids"]=[b for b in data["bids"] if b["project"] in ids and (role=="Admin" or b["contractor"]==actor)]
    if role=="Admin":
        output["advice"]=data["advice"]
        if db is not None:
            output["access"]=admin_access(db)
    output["people"]=[person(k) for k in PEOPLE if role=="Admin" or k==actor or
                      (role=="Contractor" and PEOPLE[k][0]=="Supervisor") or
                      (role=="Supervisor" and PEOPLE[k][0]=="Majdoor") or
                      any(s["worker"]==k for s in shifts) or any(p["award"]==k for p in projects)]
    output["ledger"]=scoped("ledger")
    output["updates"]=scoped("updates")
    output["reports"]=scoped("reports")
    output["audit"]=[r for r in data["audit"] if (role=="Admin" and r["action"] in ("worker_profile","store_receive")) or
                     r["project"] in ids and (role=="Admin" or r["project"] in active and r["action"]!="bid")]
    return output

ACTIONS={
"Admin":{"publish","award","fund","close","worker_profile","store_receive","store_allocate"},
"Contractor":{"bid","supervisor","task","verify","release","report"},
"Supervisor":{"reserve","attendance","assign","progress","material","review","pay","correct","report","resolve_payment","cancel_shift","overtime"},
"Majdoor":{"checkin","complete","issue","receipt","dispute"}}
def apply(data,actor,action,values):
    role=PEOPLE[actor][0]
    require(action in ACTIONS[role],"This action is outside your role.",403)
    v=values
    if action=="worker_profile":return update_profile(data,v)
    if action=="store_receive":
        v["kind"]="Receive"
        movement(data,actor,"",v)
        return ""
    if action=="publish":
        budget=integer(v["budget"])
        seed=integer(v["seed"],1,budget)
        lat,lon=float(v["lat"]),float(v["lon"])
        require(-90<=lat<=90 and -180<=lon<=180)
        p=add(data["projects"],name=text(v["name"]),scope=text(v["scope"]),site=text(v["site"]),
              days=integer(v["days"],1,3650),budget=budget,seed=seed,award=None,supervisor=None,status="Open",lat=lat,lon=lon)
        return p["id"]
    p=find(visible(data,actor),v["project"])
    key=p["id"]
    require(p["status"]!="Completed" or action in ("receipt","dispute"),"This project is closed.")
    if action=="bid":
        require(p["status"]=="Open","Bidding has closed.")
        data["bids"]=[b for b in data["bids"] if not (b["project"]==key and b["contractor"]==actor)]
        add(data["bids"],project=key,contractor=actor,amount=integer(v["amount"]),days=integer(v["days"],1,3650),note=text(v["note"]))
        data["advice"].pop(key,None)
    elif action=="award":
        require(p["status"]=="Open","Already awarded.")
        bid=find(data["bids"],v["bid"])
        require(bid["project"]==key and bid["amount"]<=p["budget"],"Check the proposal and funding limit.")
        require(p["seed"]<=bid["amount"],"The seed amount exceeds this bid.")
        p.update(award=bid["contractor"],budget=bid["amount"],status="Awarded",bid=bid["id"])
    else:
        require(p["status"]!="Open","Assign the project first.")
        ledger=data["ledger"]
        financial=totals(data,p)
        def entry(kind,amount,ref,shift=None):
            reference=text(ref)
            require(not any(row["ref"]==reference for row in ledger),"Reference already recorded.")
            add(ledger,project=key,kind=kind,amount=amount,ref=reference,shift=shift,date=today(),actor=actor)
        if action=="fund":
            amount=integer(v["amount"])
            require(amount<=p["budget"]-financial["received"],"Funding exceeds the approved budget.")
            if not financial["received"]:
                require(amount==p["seed"],"Send the planned seed amount first.")
            entry("Funding" if financial["received"] else "Seed",amount,v["ref"])
            p["status"]="Active"
        else:
            require(p["status"]=="Active" or action in ("receipt","dispute"),"Waiting for the initial funding.")
            run_site(data,p,actor,action,v,financial,entry)
    return key

def run_site(data,p,actor,action,v,financial,entry):
    key=p["id"]
    shifts=[s for s in data["shifts"] if s["project"]==key]
    tasks=[t for t in data["tasks"] if t["project"]==key]
    if action=="supervisor":
        supervisor=v["supervisor"]
        require(supervisor in PEOPLE and PEOPLE[supervisor][0]=="Supervisor")
        require(not any(other["id"]!=key and other["status"]=="Active" and other["supervisor"]==supervisor for other in data["projects"]),"Supervisor is already assigned.")
        p["supervisor"]=supervisor
    elif action=="task":
        require(p["supervisor"],"Assign a supervisor first.")
        start,end=day(v["start"]),day(v["end"])
        require(start<=end,"Check the dates.")
        require(v.get("basis","Per unit") in ("Per unit","Per day"))
        add(data["tasks"],project=key,name=text(v["name"]),skill=text(v["skill"]),start=start,end=end,basis=v.get("basis","Per unit"),
            rate=integer(v["rate"]),target=integer(v["target"]),need=integer(v["need"],1,100),progress=0)
    elif action=="reserve":
        task=find(tasks,v["task"])
        allocate(data,key,task,v)
    elif action=="progress":
        task=find(tasks,v["task"])
        task["progress"]=integer(v["progress"],0,100)
        require(task["progress"]>=round(100*sum(s["accepted"] for s in shifts if s["task"]==task["id"])/task["target"]),
                "Progress cannot be below the accepted work.")
        add(data["updates"],project=key,task=task["id"],note=text(v["note"]),progress=task["progress"],date=today())
    elif action=="store_allocate":
        v["kind"]="Allocate"
        movement(data,actor,key,v)
    elif action=="material":
        kind=v["kind"]
        require(kind in ("Receive","Use","Expense"))
        if kind=="Expense":
            amount=integer(v["amount"])
            require(amount<=financial["available"] and amount<=financial["balance"],"Insufficient funding or budget.")
            entry(kind,amount,v["ref"])
        else:movement(data,actor,key,v)
    elif action=="report":
        report=daily_report(data,p)
        add(data["reports"],**report,time=now().isoformat(),revision=1+sum(r["project"]==key and r["date"]==today() for r in data["reports"]))
    elif action=="close":
        require(tasks and all(t["progress"]==100 for t in tasks) and not financial["pending"] and all(s["status"]=="Absent" or (s["status"]=="Paid" and s["receipt"]=="Confirmed") for s in shifts),"Resolve unfinished work and confirm all payments first.")
        p["status"]="Completed"
    else:
        shift=find(shifts,v["shift"])
        require(PEOPLE[actor][0]!="Majdoor" or shift["worker"]==actor,"This is another worker’s shift.",403)
        task=find(tasks,shift["task"])
        status=shift["status"]
        require(shift["date"]<=today() or action=="cancel_shift","This shift has not started.")
        if action=="cancel_shift":
            require(status=="Reserved" and shift["date"]>=today(),"Only unstarted shifts can be removed.")
            v.update(worker=shift["worker"],date=shift["date"],task=shift["task"])
            data["shifts"].remove(shift)
        elif action=="overtime":
            require(status in ("Present","Assigned","Submitted","Reviewed","Returned"),"Overtime can only change before wage approval.")
            hours=integer(v.get("overtime_hours"),0,16)
            require(not hours or shift.get("basis")=="Per day" or shift.get("daily_wage"),"Set a daily wage before assigning piecework with overtime.")
            v.update(previous=shift.get("overtime_hours",0),reason=text(v["reason"]))
            shift["overtime_hours"]=hours
        elif action=="checkin":
            pending_photo=status=="Check-in pending" and not shift.get("photo") and v.get("photo")
            require((status=="Reserved" or pending_photo) and shift["date"]==today(),"No open shift today.")
            gps=v.get("gps")
            distance=None
            if gps:
                require(-90<=gps["lat"]<=90 and -180<=gps["lon"]<=180 and 0<=gps["accuracy"]<=100000)
                dy=(gps["lat"]-p["lat"])*111320
                dx=(gps["lon"]-p["lon"])*111320*math.cos(math.radians(p["lat"]))
                distance=round(math.hypot(dx,dy))
            shift.update(status="Check-in pending",arrival=now().isoformat(),gps=gps,photo=v.get("photo"),source=v.get("source","chat"),distance=distance)
        elif action=="attendance":
            require(status in ("Reserved","Check-in pending"))
            if v["status"]=="Absent":
                require(not integer(v.get("overtime_hours") or 0,0,16),"An absence cannot include overtime.")
                shift["overtime_hours"]=0
                shift.update(status="Absent",reason=text(v["reason"]))
            else:
                require(v["status"]=="Present" and status=="Check-in pending","Review a check-in first.")
                require(shift.get("photo"),"A check-in photo is required before attendance approval.")
                require(v.get("photoReviewed") is True,"Confirm the check-in photo review.")
                if not shift["gps"] or shift.get("distance",0)>150 or shift["gps"]["accuracy"]>100:
                    require(v.get("reason","").strip(),"Location needs manual review. Enter a reason.")
                    shift["reason"]=text(v["reason"])
                hours=integer(v.get("overtime_hours") or 0,0,16)
                require(not hours or shift.get("basis")=="Per day" or shift.get("daily_wage"),"Overtime requires a daily wage on this shift.")
                shift.update(status="Present",attendance_by=actor,overtime_hours=hours)
        elif action=="assign":
            require(status=="Present","Verify attendance first.")
            shift.update(status="Assigned",instruction=text(v["instruction"]),deadline=text(v["deadline"]))
        elif action=="issue":
            require(status in ("Assigned","Returned"))
            add(data["updates"],project=key,task=task["id"],note=text(v["note"]),date=today(),worker=actor)
        elif action=="complete":
            pending_photo=status=="Submitted" and not shift["photos"][-1] and v.get("photo")
            require(status in ("Assigned","Returned") or pending_photo,"No task awaiting submission.")
            quantity=integer(v["quantity"],1,task["target"])
            shift.update(status="Submitted",quantity=quantity,photos=shift["photos"]+[v.get("photo")],source=v.get("source","chat"))
        elif action=="review":
            require(status=="Submitted")
            accepted=integer(v["accepted"],0,shift["quantity"])
            if accepted:
                require(shift["photos"] and shift["photos"][-1],"A work photo is required before approval.")
                require(v.get("photoReviewed") is True,"Confirm the work photo review.")
            if accepted<shift["quantity"]:shift["reason"]=text(v["reason"])
            require(accepted+sum(s["accepted"] for s in shifts if s["task"]==task["id"] and s!=shift)<=task["target"],"Output exceeds the task target.")
            shift.update(status="Reviewed" if accepted else "Returned",accepted=accepted,
                         reviewed_by=actor,reviewed_photo=shift["photos"][-1] if shift["photos"] else None)
            task["progress"]=max(task["progress"],round(100*sum(s["accepted"] for s in shifts if s["task"]==task["id"])/task["target"]))
        elif action=="verify":
            require(status=="Reviewed","Supervisor review required.")
            earned=wage(shift)
            require(earned<=financial["balance"],"Insufficient budget.")
            shift.update(status="Verified",earned=earned,reviewer=actor)
        elif action=="release":
            require(status=="Verified","Verify the work before releasing funds.")
            require(shift["earned"]<=financial["available"],"Insufficient funding.")
            entry("Release",shift["earned"],v["ref"],shift["id"])
            shift["status"]="Released"
        elif action=="pay":
            require(status=="Released","Funds must be released first.")
            require(shift.get("receipt") not in ("Awaiting receipt","Disputed"),"Resolve the previous payout before recording another.")
            amount=payment_amount(v["amount"],cash(shift["earned"]-shift["paid"]))
            entry("Payout",amount,v["ref"],shift["id"])
            shift["paid"]=cash(shift["paid"]+amount)
            shift["last_payout"]=amount
            shift["payout_ref"]=v["ref"]
            shift["paid_by"]=actor
            shift["paid_at"]=now().isoformat(timespec="seconds")
            shift["receipt"]="Awaiting receipt"
            if shift["paid"]==shift["earned"]:shift["status"]="Paid"
        elif action in ("receipt","dispute"):
            require(shift["paid"] and shift["receipt"]=="Awaiting receipt")
            v["amount"]=shift.get("last_payout",shift["paid"])
            v["ref"]=shift.get("payout_ref")
            shift["receipt"]="Confirmed" if action=="receipt" else "Disputed"
        elif action=="resolve_payment":
            require(shift.get("receipt")=="Disputed","This payment is no longer disputed.")
            require(v.get("resolution") in ("Request confirmation","Reverse payout"),"Choose how to resolve this payment.")
            v["reason"]=text(v.get("reason"))
            v["amount"]=shift["last_payout"]
            v["ref"]=shift["payout_ref"]
            if v["resolution"]=="Request confirmation":
                shift["receipt"]="Awaiting receipt"
            else:
                entry("Payout reversal",v["amount"],"REV-"+secrets.token_hex(8),shift["id"])
                data["ledger"][-1]["reverses"]=v["ref"]
                shift["paid"]=cash(shift["paid"]-v["amount"])
                shift["status"]="Released"
                reversed_refs={r["reverses"] for r in data["ledger"] if r["kind"]=="Payout reversal"}
                previous=next((r for r in reversed(data["ledger"]) if r.get("shift")==shift["id"]
                               and r["kind"]=="Payout" and r["ref"] not in reversed_refs),None)
                shift["receipt"]="Confirmed" if shift["paid"] else None
                shift["last_payout"]=previous["amount"] if previous else 0
                shift["payout_ref"]=previous["ref"] if previous else None
                shift.pop("paid_at",None)
                shift["paid_by"]=previous["actor"] if previous else None
        elif action=="correct":
            require(status in ("Absent","Present","Check-in pending"))
            v["previous"]=dict(status=status,overtime_hours=shift.get("overtime_hours",0))
            shift["overtime_hours"]=0
            shift.update(status="Check-in pending",reason=text(v["reason"]))

def commit(data,db,actor,action,values,version):
    require(version==data["version"],"Records changed. Refresh and review again.",409)
    if action=="pay_day":
        require(PEOPLE[actor][0]=="Supervisor","Supervisor only.",403)
        project=find(visible(data,actor),values.get("project"))
        shifts=[s for s in data["shifts"] if s["project"]==project["id"] and s["date"]==today() and s["status"]=="Released"
                and s.get("receipt") not in ("Awaiting receipt","Disputed")]
        require(shifts,"No released wages to pay today.")
        ref=text(values.get("ref"))
        for shift in shifts:
            commit(data,db,actor,"pay",dict(project=project["id"],shift=shift["id"],
                   amount=cash(shift["earned"]-shift["paid"]),ref=ref+"-"+shift["worker"]),data["version"])
        return project["id"]
    try:
        key=apply(data,actor,action,values)
        if action in ("attendance","review","verify","release","pay"):
            shift=find(data["shifts"],values["shift"])
            if action=="attendance" and values["status"]=="Present":
                require(db.execute("select 1 from evidence where id=?",(shift["photo"],)).fetchone(),"Check-in photo missing.")
            if action in ("review","verify","release","pay") and shift["accepted"]:
                proof=shift.get("reviewed_photo")
                require(proof and proof==shift["photos"][-1] and db.execute("select 1 from evidence where id=?",(proof,)).fetchone(),
                        "Supervisor approval of the work photo is required.")
    except (KeyError,TypeError,ValueError,OverflowError):
        raise HTTPException(422,"Check the entered details.") from None
    data["version"]+=1
    add(data["audit"],project=key,actor=actor,action=action,time=now().isoformat(),details=values)
    return key
