"""Sitewise exports share the role-scoped workspace used by the dashboard."""
import csv
import io
from xml.sax.saxutils import escape

from .operations import PEOPLE, require


def sections(state,project_id):
    projects=[p for p in state["projects"] if not project_id or p["id"]==project_id]
    require(projects,"No accessible project.",403)
    def name(key):
        return PEOPLE[key][1] if key in PEOPLE else "Unassigned"
    def percent(value):
        return "—" if value is None else f"{value}%"
    for project in projects:
        key=project["id"]
        def scoped(field):
            return [row for row in state[field] if row["project"]==key]
        yield "Project",["Name","Site","Status","Contractor","Supervisor"],[
            [project["name"],project["site"],project["status"],name(project["award"]),name(project["supervisor"])]]
        if "totals" not in project:continue
        plan=project["schedule"]
        yield "Progress",["Planned","Actual","Delayed tasks","Overdue tasks"],[
            [percent(plan["planned"]),percent(plan["actual"]),plan["delayed"],plan["overdue"]]]
        tasks=scoped("tasks")
        shifts=scoped("shifts")
        day=state["date"]
        def shortage(task):
            if not task["start"]<=day<=task["end"] or task["progress"]==100:return 0
            assigned=sum(s["date"]==day and s["task"]==task["id"] and s["status"]!="Absent" for s in shifts)
            return max(0,task["need"]-assigned)
        yield "Tasks",["Task","Start","End","Plan","Actual","Status","Days overdue","Shortage"],[
            [t["name"],t["start"],t["end"],percent(t["planned"]),percent(t["progress"]),t["status"],t["overdue_days"],shortage(t)] for t in tasks]
        yield "Site stock",["Material","Unit","Direct receipts","Allocated","Used","Remaining","Cost INR"],[
            [r[k] for k in ("item","unit","received","allocated","used","remaining","cost")] for r in project["stock"]]
        yield "Stock movements",["Date","Movement","Material","Quantity","Unit","Cost INR","Reference"],[
            [r["date"],r["kind"],r.get("item","Cement"),r["amount"],r.get("unit","bags"),r.get("cost",0),r["ref"]]
            for r in scoped("ledger") if r["kind"] in ("Receive","Allocate","Use")]
        totals=project["totals"]
        yield "Financial summary (INR)",["Budget","Funding","Labour","Material","Other costs","Spent","Budget left"],[
            [project["budget"],totals["received"],totals["labour"],totals["material"],totals["expense"]-totals["material"],totals["spent"],totals["balance"]]]
        yield "Payments (INR)",["Released","Paid","Due","Available funds"],[
            [totals[k] for k in ("released","paid","pending","available")]]
        yield "Workforce and wages (INR)",["Date","Worker","Status","OT hours","Approved","Paid","Due","Receipt"],[
            [s["date"],name(s["worker"]),s["status"],s.get("overtime_hours",0),s["earned"],s["paid"],round(s["earned"]-s["paid"],2),s.get("receipt") or "—"] for s in shifts]
        titles={t["id"]:t["name"] for t in tasks}
        yield "Daily updates",["Date","Task","Progress","Note"],[
            [u["date"],titles.get(u["task"],"—"),percent(u.get("progress")),u["note"]] for u in scoped("updates")]
        yield "Daily reports (INR)",["Date","Revision","Present","Absent","Pending","Spending","Due"],[
            [r[k] for k in ("date","revision","present","absent","pending","spending","due")] for r in scoped("reports")]
    if not project_id and "central_stock" in state:
        yield "Central store",["Material","Unit","Received","Allocated","Remaining"],[
            [r[k] for k in ("item","unit","received","allocated","remaining")] for r in state["central_stock"]]


def export_report(state,project_id,fmt):
    require(state["user"]["role"]!="Majdoor","Management reports are restricted.",403)
    title=f"Sitewise management report  |  {state['date']}  |  {state['user']['role']}  |  Workspace revision {state['version']}"
    tables=list(sections(state,project_id))
    if fmt=="csv":
        stream=io.StringIO()
        writer=csv.writer(stream)
        writer.writerow([title])
        for label,headers,rows in tables:
            writer.writerow([])
            writer.writerow([label])
            writer.writerow(headers)
            for row in rows:
                writer.writerow(["'"+value if isinstance(value,str) and value.lstrip().startswith(("=","+","-","@")) else value for value in row])
        return stream.getvalue().encode("utf-8-sig")
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import SimpleDocTemplate, Paragraph, LongTable, Spacer, KeepTogether
    output=io.BytesIO()
    doc=SimpleDocTemplate(output,pagesize=landscape(A4),leftMargin=32,rightMargin=32,topMargin=36,bottomMargin=36)
    heading=ParagraphStyle("Heading",fontName="Helvetica-Bold",fontSize=13,leading=18,textColor=colors.HexColor("#283c32"),spaceBefore=12,spaceAfter=6)
    body=ParagraphStyle("Cell",fontName="Helvetica",fontSize=9,leading=12)
    head=ParagraphStyle("Head",parent=body,fontName="Helvetica-Bold",textColor=colors.white)
    story=[Paragraph(escape(title),heading)]
    for label,headers,rows in tables:
        if not rows:continue
        cells=[[Paragraph(escape(h),head) for h in headers]]
        cells.extend([[Paragraph(escape(str(v)),body) for v in row] for row in rows])
        table=LongTable(cells,colWidths=[(doc.width-14)/len(headers)]*len(headers),repeatRows=1,
                        style=[("BACKGROUND",(0,0),(-1,0),colors.HexColor("#304c3f")),
                               ("ROWBACKGROUNDS",(0,1),(-1,-1),[colors.HexColor("#f5f2eb"),colors.white]),
                               ("VALIGN",(0,0),(-1,-1),"TOP"),("TOPPADDING",(0,0),(-1,-1),6),
                               ("BOTTOMPADDING",(0,0),(-1,-1),6)])
        story.append(KeepTogether([Paragraph(label,heading),table,Spacer(1,4)]))
    doc.build(story)
    return output.getvalue()
