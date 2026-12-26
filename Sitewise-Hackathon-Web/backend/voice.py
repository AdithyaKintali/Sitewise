import os
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field
import requests
import base64

router = APIRouter(prefix="/api/voice")
languages = {"en-IN","hi-IN","gu-IN","mr-IN","bn-IN","ta-IN","te-IN","kn-IN","ml-IN","pa-IN","or-IN"}
recognition = languages | {"ur-IN","ne-NP","as-IN"}

def sarvam(endpoint, **kwargs):
    key = os.getenv("SARVAM_API_KEY")
    if not key:
        raise HTTPException(503,"Speech unavailable")
    try:
        result = requests.post("https://api.sarvam.ai/"+endpoint,
                               headers={"api-subscription-key":key},timeout=15,**kwargs)
        result.raise_for_status()
        return result.json()
    except (ValueError,requests.RequestException):
        raise HTTPException(503,"Speech unavailable") from None

@router.get("/settings")
def settings():
    configured = bool(os.getenv("SARVAM_API_KEY"))
    return {"recognition":sorted(recognition) if configured else [],
            "speech":sorted(languages) if configured else [],
            "natural":bool(os.getenv("NVIDIA_API_KEY"))}

class Reply(BaseModel):
    lang: str
    text: str = Field(min_length=1,max_length=800)

@router.post("/speak")
def speak(reply: Reply):
    if reply.lang not in languages:
        raise HTTPException(422,"Unsupported language")
    payload = dict(text=reply.text,language_code=reply.lang.replace("or-IN","od-IN"),
                   model="bulbul:v4-flash",speaker="kavya_hi_conversational")
    result = sarvam("text-to-speech",json=payload)
    try:
        return Response(base64.b64decode(result["audios"][0]),media_type="audio/wav")
    except (KeyError,IndexError,TypeError,ValueError):
        raise HTTPException(503,"Speech unavailable") from None

@router.post("/listen")
async def listen(request: Request,lang: str):
    mime = request.headers.get("content-type","").split(";")[0]
    if lang not in recognition or mime not in ("audio/webm","audio/mp4","audio/wav","audio/ogg"):
        raise HTTPException(422,"Unsupported recording")
    audio = await request.body()
    if not 0 < len(audio) <= 3000000:
        raise HTTPException(422,"Invalid recording")
    from starlette.concurrency import run_in_threadpool
    data = dict(model="saaras:v4",language_code=lang.replace("or-IN","od-IN"),mode="transcribe")
    result = await run_in_threadpool(sarvam,"speech-to-text",data=data,
                                     files={"file":("voice."+mime.split("/")[1],audio,mime)})
    return {"transcript":result.get("transcript","")}

