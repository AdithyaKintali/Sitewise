"""Management figures calculated from a single role-filtered snapshot."""
from datetime import date
from decimal import Decimal

def total(rows, key):
    return float(sum(Decimal(str(row[key])) for row in rows))

def schedule(task, current):
    start=date.fromisoformat(task["start"])
    end=date.fromisoformat(task["end"])
    elapsed=(current-start).days+1
    planned=min(100,max(0,int(100*elapsed/((end-start).days+1)+0.5)))
    actual=task["progress"]
    status=("Complete" if actual==100 else "Overdue" if current>end else
            "Behind plan" if actual<planned else "On track")
    return dict(planned=planned,status=status,overdue_days=(current-end).days if status=="Overdue" else 0)

def build_report(data, role):
    today = data['today']
    current = date.fromisoformat(today)
    workers = data['workers']
    sites = data['sites']
    attendance = data['attendance']
    roster = {row['worker']: row for row in attendance if row['date'] == today}
    active = [a for a in data['assignments'] if a['start'] <= today <= a['end']]
    assigned = {a['worker'] for a in active}
    available = [i for i, w in enumerate(workers) if w['available'] and i not in assigned]
    statuses = {i: roster[i]['status'] if i in roster else 'Pending' for i in assigned}
    counts = {status.lower(): list(statuses.values()).count(status)
              for status in ('Present', 'Absent', 'Pending')}
    team = [dict(a, name=workers[a['worker']]['name'], skill=workers[a['worker']]['skill'],
                 status=statuses[a['worker']]) for a in active]
    report = dict(date=today, version=data['version'], role=role,
                  workforce=dict(total=len(workers), assigned=len(assigned),
                                 available=len(available), available_ids=available,
                                 team=team, **counts),
                  tasks=[], materials=[], projects=[], attendance=attendance,
                  updates=[], corrections=[], movements=data['moves'],
                  sites=[dict(id=i, name=s['name'], project=s['project']) for i,s in enumerate(sites)],
                  workers=[dict(id=i, name=w['name'], skill=w['skill']) for i,w in enumerate(workers)],
                  assignments=data['assignments'])
    for i, task in enumerate(data['tasks']):
        start = date.fromisoformat(task['start'])
        end = date.fromisoformat(task['end'])
        plan=schedule(task,current)
        crew = [a for a in team if a['task']==i]
        covered = sum(a['status']!='Absent' and a['skill']==task['skill'] for a in crew)
        actual = task['progress']
        shortage = max(0, task['need']-covered) if start<=current<=end and actual<100 else 0
        report['tasks'].append(dict(task, id=i, **plan,
                                    covered=covered, shortage=shortage, assigned=len(crew)))
    for change in data['history']:
        if change['action']=='correct':
            report['corrections'].append(change)
        if change['action']=='update':
            report['updates'].append(change)
    for item, unit in data['units'].items():
        moves = [m for m in data['moves'] if m['item']==item]
        received = sum(m['qty'] for m in moves if m['kind']=='Receive')
        allocations = []
        for i, site in enumerate(sites):
            allocated = sum(m['qty'] for m in moves if m['kind']=='Allocate' and m['site']==i)
            used = sum(m['qty'] for m in moves if m['kind']=='Use' and m['site']==i)
            allocations.append(dict(site=i, allocated=allocated, used=used, remaining=allocated-used))
        central = received-sum(a['allocated'] for a in allocations)
        report['materials'].append(dict(item=item, unit=unit, received=received,
                                        central=central, sites=allocations))
    for project in data['projects']:
        ids = [i for i, site in enumerate(sites) if site['project']==project['name']]
        tasks = [task for task in report['tasks'] if task['site'] in ids]
        row = dict(name=project['name'], sites=ids, delayed=sum(t['status'] in ('Overdue','Behind plan') for t in tasks),
                   progress=round(sum(t['progress'] for t in tasks)/len(tasks),1) if tasks else None)
        if role!='Supervisor':
            ledger = [f for f in data['finance'] if f['site'] in ids]
            labour = total([a for a in attendance if a['site'] in ids], 'cost')
            expenses = total([f for f in ledger if f['kind']=='Expense'], 'amount')
            funding = total([f for f in ledger if f['kind']=='Funding'], 'amount')
            spent = round(labour+expenses,2)
            budget = project['budget']
            row.update(budget=budget, received=funding, labour=labour, expenses=expenses, spent=spent,
                       budget_left=round(budget-spent,2), funding_left=round(funding-spent,2),
                       allocated=sum(sites[i]['budget'] for i in ids))
        report['projects'].append(row)
    if role!='Supervisor':
        for i, site in enumerate(sites):
            report['sites'][i]['budget']=site['budget']
        report['finance'] = data['finance']
        report['labour'] = total(attendance,'cost')
        report['spent'] = round(report['labour']+total([f for f in data['finance'] if f['kind']=='Expense'],'amount'),2)
    return report
