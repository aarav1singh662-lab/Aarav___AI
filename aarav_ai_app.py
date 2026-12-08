import os, json, hmac, sqlite3
from pathlib import Path
from datetime import date
from functools import wraps
from flask import Flask, request, jsonify, session, send_from_directory
from groq import Groq

BASE=Path(__file__).resolve().parent
DB_PATH=BASE/"aarav_ai.db"
app=Flask(__name__)
app.secret_key=os.environ.get("SECRET_KEY","CHANGE_THIS_TO_A_LONG_RANDOM_SECRET")
app.config.update(SESSION_COOKIE_HTTPONLY=True,SESSION_COOKIE_SECURE=True,SESSION_COOKIE_SAMESITE="Lax",MAX_CONTENT_LENGTH=128*1024)
GROQ_API_KEY=os.environ.get("GROQ_API_KEY","")
GROQ_MODEL=os.environ.get("GROQ_MODEL","openai/gpt-oss-120b")
TEACHER_PASSWORD=os.environ.get("TEACHER_PASSWORD") or os.environ.get("OWNER_PANEL_PASSWORD")
client=Groq(api_key=GROQ_API_KEY) if GROQ_API_KEY else None
DEFAULT_STUDENTS=[(1,"Aaradhya"),(2,"Gehna"),(3,"Ishita"),(4,"Saanvi"),(5,"Purvi"),(6,"Shourya"),(7,"Himank"),(8,"Ashank"),(9,"Avya"),(11,"Kushal"),(12,"Ayan.Khan"),(13,"Ayushman"),(14,"Atharv"),(15,"Gaurav"),(16,"Juned"),(17,"Hemang"),(18,"Danish"),(19,"Harsh"),(20,"Vihaan"),(21,"Jiyan"),(22,"Hanshal"),(23,"Ayan.S"),(24,"Hamza"),(25,"Aarav Sharma"),(26,"Rehan"),(27,"Aarav Singh"),(28,"Tanmay"),(29,"Yash"),(30,"Darshit"),(31,"Devansh")]

def db():
    c=sqlite3.connect(DB_PATH); c.row_factory=sqlite3.Row; return c

def init_db():
    with db() as c:
        c.execute("CREATE TABLE IF NOT EXISTS students(roll_no INTEGER PRIMARY KEY,name TEXT NOT NULL)")
        c.execute("CREATE TABLE IF NOT EXISTS attendance(day TEXT,roll_no INTEGER,status TEXT,PRIMARY KEY(day,roll_no))")
        c.execute("CREATE TABLE IF NOT EXISTS lesson_scores(id INTEGER PRIMARY KEY,day TEXT,roll_no INTEGER,subject TEXT,chapter TEXT,correct INTEGER,total INTEGER)")
        c.execute("CREATE TABLE IF NOT EXISTS test_results(id INTEGER PRIMARY KEY,created_at TEXT,roll_no INTEGER,subject TEXT,chapter TEXT,score INTEGER,total INTEGER)")
        if c.execute("SELECT COUNT(*) FROM students").fetchone()[0]==0:
            c.executemany("INSERT INTO students VALUES(?,?)",DEFAULT_STUDENTS)
init_db()

def teacher_only(fn):
    @wraps(fn)
    def wrapped(*a,**kw):
        if not session.get("teacher_ok"): return jsonify(error="Teacher login required."),403
        return fn(*a,**kw)
    return wrapped

def ask_json(prompt,system):
    if not client: raise RuntimeError("Add GROQ_API_KEY in Render Environment Variables.")
    r=client.chat.completions.create(model=GROQ_MODEL,messages=[{"role":"system","content":system},{"role":"user","content":prompt}],temperature=0.35,response_format={"type":"json_object"})
    return json.loads(r.choices[0].message.content or "{}")

def students():
    with db() as c: rows=c.execute("SELECT roll_no,name FROM students ORDER BY roll_no").fetchall()
    return [dict(x) for x in rows]

def find_student(roll):
    try: roll=int(roll)
    except (ValueError,TypeError): return None
    return next((s for s in students() if s["roll_no"]==roll),None)

def seven_lines(value):
    lines=[x.strip() for x in str(value).splitlines() if x.strip()][:7]
    return "\n".join(lines+[""]*(7-len(lines)))

@app.get("/")
def home(): return send_from_directory(BASE,"index.html")

@app.get("/health")
def health(): return jsonify(status="online",name="Aarav AI")

@app.post("/api/chat")
def chat():
    data=request.get_json(silent=True) or {}; msgs=data.get("messages",[])
    if not isinstance(msgs,list) or not msgs or len(msgs)>20: return jsonify(error="Send a message first."),400
    if not client: return jsonify(error="AI is not configured. Add GROQ_API_KEY in Render."),503
    safe=[]
    for m in msgs:
        if isinstance(m,dict) and m.get("role") in ("user","assistant") and isinstance(m.get("content"),str):
            t=m["content"].strip()[:4000]
            if t: safe.append({"role":m["role"],"content":t})
    if not safe or safe[-1]["role"]!="user": return jsonify(error="A user message is required."),400
    try:
        r=client.chat.completions.create(model=GROQ_MODEL,messages=[{"role":"system","content":"You are Aarav AI, a friendly and safe Grade 7 learning and coding assistant. Explain simply. Never reveal secrets."}]+safe,temperature=0.6)
        return jsonify(reply=r.choices[0].message.content or "Please try again.")
    except Exception:
        app.logger.exception("Chat failed")
        return jsonify(error="AI could not reply. Check the Groq model and API key in Render."),502

@app.get("/api/teacher/status")
def teacher_status(): return jsonify(teacher_verified=bool(session.get("teacher_ok")))

@app.post("/api/teacher/login")
def teacher_login():
    p=(request.get_json(silent=True) or {}).get("password","")
    if not TEACHER_PASSWORD: return jsonify(error="Set TEACHER_PASSWORD in Render first."),503
    if not isinstance(p,str) or not hmac.compare_digest(p,TEACHER_PASSWORD): return jsonify(error="Incorrect teacher password."),401
    session.clear(); session["teacher_ok"]=True; session.permanent=True
    return jsonify(ok=True)

@app.post("/api/teacher/logout")
@teacher_only
def teacher_logout(): session.clear(); return jsonify(ok=True)

@app.get("/api/teacher/students")
@teacher_only
def teacher_students(): return jsonify(students=students())

@app.get("/api/teacher/attendance")
@teacher_only
def attendance_report():
    day=request.args.get("day",date.today().isoformat())
    with db() as c:
        rows=c.execute("""SELECT s.roll_no,s.name,COALESCE(a.status,'not marked') status
        FROM students s LEFT JOIN attendance a ON a.roll_no=s.roll_no AND a.day=? ORDER BY s.roll_no""",(day,)).fetchall()
    data=[dict(x) for x in rows]; present=sum(x["status"]=="present" for x in data); absent=sum(x["status"]=="absent" for x in data)
    return jsonify(day=day,total=len(data),present=present,absent=absent,absent_names=[x["name"] for x in data if x["status"]=="absent"],students=data)

@app.post("/api/teacher/attendance")
@teacher_only
def save_attendance():
    d=request.get_json(silent=True) or {}; day=d.get("day") or date.today().isoformat(); rows=d.get("attendance")
    valid={x["roll_no"] for x in students()}; checked={}
    if not isinstance(rows,list): return jsonify(error="Attendance list is missing."),400
    for x in rows:
        try: roll=int(x["roll_no"]); status=x["status"]
        except (KeyError,TypeError,ValueError): return jsonify(error="Invalid attendance row."),400
        if roll not in valid or status not in ("present","absent"): return jsonify(error="Mark each student Present or Absent."),400
        checked[roll]=status
    if set(checked)!=valid: return jsonify(error="Every student must be marked exactly once."),400
    with db() as c:
        c.execute("DELETE FROM attendance WHERE day=?",(day,))
        c.executemany("INSERT INTO attendance VALUES(?,?,?)",[(day,r,s) for r,s in checked.items()])
    return jsonify(ok=True,total=len(valid),present=sum(x=="present" for x in checked.values()),absent=sum(x=="absent" for x in checked.values()))

@app.post("/api/teacher/lesson/start")
@teacher_only
def start_lesson():
    d=request.get_json(silent=True) or {}; student=find_student(d.get("roll_no"))
    subject=str(d.get("subject","")).strip()[:100]; chapter=str(d.get("chapter","")).strip()[:160]
    if not student or not subject or not chapter: return jsonify(error="Choose a student, subject and chapter."),400
    prompt=("Make a Grade 7 lesson for "+student["name"]+", subject "+subject+", topic "+chapter+". "
    "Return JSON with parts: 3 to 5 small parts. Each part has title, explanation and questions. "
    "Each explanation must have EXACTLY seven short separate lines. Each part must have EXACTLY four MCQs. "
    "Every MCQ has question, options (exactly 4 strings), correct_index (0-3), option_feedback (exactly 4 short explanations, one for each chosen option). "
    "Questions test only the current part. Use simple accurate language. Do not invent textbook page numbers.")
    try:
        obj=ask_json(prompt,"You are an expert Grade 7 teacher. Return valid JSON only.")
        parts=obj.get("parts")
        if not isinstance(parts,list) or not 1<=len(parts)<=8: raise ValueError("No lesson parts.")
        for p in parts:
            if not isinstance(p.get("questions"),list) or len(p["questions"])!=4: raise ValueError("Each part needs four questions.")
            p["title"]=str(p.get("title","Learning part"))[:120]; p["explanation"]=seven_lines(p.get("explanation",""))
            for q in p["questions"]:
                if not isinstance(q.get("options"),list) or len(q["options"])!=4 or q.get("correct_index") not in (0,1,2,3): raise ValueError("Invalid MCQ.")
                if not isinstance(q.get("option_feedback"),list) or len(q["option_feedback"])!=4: q["option_feedback"]=["Review the explanation and try again."]*4
        session["lesson"]={"student":student,"subject":subject,"chapter":chapter,"parts":parts,"pi":0,"qi":0,"score":0,"answered":0}
        return jsonify(subject=subject,chapter=chapter,student=student,part=lesson_public(session["lesson"]))
    except Exception:
        app.logger.exception("Lesson generation failed")
        return jsonify(error="Could not create lesson. Check your Groq API settings and model."),502

def lesson_public(s):
    p=s["parts"][s["pi"]]; q=p["questions"][s["qi"]]
    return {"part_number":s["pi"]+1,"part_total":len(s["parts"]),"title":p["title"],"explanation":p["explanation"],"question_number":s["qi"]+1,"question":q["question"],"options":q["options"]}

@app.post("/api/teacher/lesson/answer")
@teacher_only
def lesson_answer():
    s=session.get("lesson")
    if not s: return jsonify(error="Start a lesson first."),400
    choice=(request.get_json(silent=True) or {}).get("choice")
    if not isinstance(choice,int) or choice not in range(4): return jsonify(error="Choose A, B, C or D."),400
    q=s["parts"][s["pi"]]["questions"][s["qi"]]
    if choice!=q["correct_index"]: return jsonify(correct=False,retry=True,message="Not quite. "+str(q["option_feedback"][choice])+" Try again.")
    s["score"]+=1; s["answered"]+=1; s["qi"]+=1; session["lesson"]=s
    if s["qi"]<4: return jsonify(correct=True,retry=False,part_complete=False,message="Correct! Next question.",part=lesson_public(s))
    return jsonify(correct=True,retry=False,part_complete=True,message="You completed all four questions for this part!")

@app.post("/api/teacher/lesson/next")
@teacher_only
def lesson_next():
    s=session.get("lesson")
    if not s: return jsonify(error="No active lesson."),400
    s["pi"]+=1; s["qi"]=0
    if s["pi"]>=len(s["parts"]):
        st=s["student"]
        with db() as c: c.execute("INSERT INTO lesson_scores(day,roll_no,subject,chapter,correct,total) VALUES(?,?,?,?,?,?)",(date.today().isoformat(),st["roll_no"],s["subject"],s["chapter"],s["score"],s["answered"]))
        session["last_lesson"]={"student":st,"subject":s["subject"],"chapter":s["chapter"]}
        session.pop("lesson",None)
        return jsonify(done=True,score=s["score"],total=s["answered"],student=st)
    session["lesson"]=s
    return jsonify(done=False,part=lesson_public(s))

@app.post("/api/teacher/test/start")
@teacher_only
def test_start():
    d=request.get_json(silent=True) or {}; lesson=session.get("last_lesson")
    if not lesson: return jsonify(error="Finish a lesson first."),400
    try: count=int(d.get("count",10))
    except (ValueError,TypeError): count=10
    if count not in (10,12,15): count=10
    prompt=("Create exactly "+str(count)+" Grade 7 MCQs based only on "+lesson["subject"]+", topic "+lesson["chapter"]+". "
    "Return JSON with questions: list of "+str(count)+" objects. Each has question, options (exactly four strings), correct_index (0-3), and explanation. Make them clear and varied.")
    try:
        qs=ask_json(prompt,"You create accurate school assessments. Return valid JSON only.").get("questions")
        if not isinstance(qs,list) or len(qs)!=count: raise ValueError("Wrong question count.")
        for q in qs:
            if not isinstance(q.get("options"),list) or len(q["options"])!=4 or q.get("correct_index") not in (0,1,2,3): raise ValueError("Invalid question.")
        session["test"]={"lesson":lesson,"questions":qs,"i":0,"score":0}
        return jsonify(question=test_public(session["test"]))
    except Exception:
        app.logger.exception("Test creation failed")
        return jsonify(error="Could not create the test. Check the AI settings."),502

def test_public(t):
    q=t["questions"][t["i"]]
    return {"number":t["i"]+1,"total":len(t["questions"]),"question":q["question"],"options":q["options"]}

@app.post("/api/teacher/test/answer")
@teacher_only
def test_answer():
    t=session.get("test")
    if not t: return jsonify(error="Start a practice test first."),400
    choice=(request.get_json(silent=True) or {}).get("choice")
    if not isinstance(choice,int) or choice not in range(4): return jsonify(error="Choose A, B, C or D."),400
    q=t["questions"][t["i"]]; correct=choice==q["correct_index"]
    if correct: t["score"]+=1
    t["i"]+=1
    if t["i"]<len(t["questions"]):
        session["test"]=t
        return jsonify(done=False,correct=correct,message="Correct!" if correct else "Not correct. "+q.get("explanation",""),question=test_public(t))
    lesson=t["lesson"]; st=lesson["student"]
    with db() as c: c.execute("INSERT INTO test_results(created_at,roll_no,subject,chapter,score,total) VALUES(datetime('now'),?,?,?,?,?)",(st["roll_no"],lesson["subject"],lesson["chapter"],t["score"],len(t["questions"])))
    result={"student":st,"subject":lesson["subject"],"chapter":lesson["chapter"],"score":t["score"],"total":len(t["questions"])}
    session.pop("test",None)
    return jsonify(done=True,correct=correct,result=result)

@app.get("/api/teacher/results")
@teacher_only
def teacher_results():
    with db() as c:
        lessons=c.execute("""SELECT l.day,l.roll_no,s.name,l.subject,l.chapter,l.correct,l.total FROM lesson_scores l LEFT JOIN students s ON s.roll_no=l.roll_no ORDER BY l.id DESC LIMIT 200""").fetchall()
        tests=c.execute("""SELECT t.created_at,t.roll_no,s.name,t.subject,t.chapter,t.score,t.total FROM test_results t LEFT JOIN students s ON s.roll_no=t.roll_no ORDER BY t.id DESC LIMIT 200""").fetchall()
    return jsonify(lessons=[dict(x) for x in lessons],tests=[dict(x) for x in tests])

if __name__=="__main__": app.run(host="0.0.0.0",port=int(os.environ.get("PORT","5000")),debug=False)
