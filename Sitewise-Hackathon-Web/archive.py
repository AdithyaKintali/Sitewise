import json, sqlite3
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from backend import app as site
from backend import operations

app=FastAPI(docs_url=None,redoc_url=None,openapi_url=None)

@app.get('/archive',response_class=HTMLResponse)
def archive():
    return open('archive.html',encoding='utf8').read()

@app.get('/api/archive')
def records(request:Request):
    operations.require(site.actor(request)=='admin','Admin only',403)
    if site.demo_mode():
        with sqlite3.connect('file:data/sitewise.db?mode=ro',uri=True) as db:
            data=json.loads(db.execute('select content from workspace where id=1').fetchone()[0])
    else:
        with operations.connection() as db:
            data=db.execute('select data::text from legacy_workspace where id=1').fetchone()
            operations.require(data,'Archive unavailable',404)
            data=json.loads(data[0])
    return JSONResponse(data,headers={'Cache-Control':'no-store'})

app.mount('/',site.app)
