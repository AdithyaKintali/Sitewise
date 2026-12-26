"""Inventory quantities are recorded in the material's fixed unit."""
from .reports import total

UNITS={"Cement":"bags","Steel":"kg","Sand":"m³","Bricks":"pieces"}

def item_of(row):
    return row.get("item","Cement")

def stock(rows,central=False):
    items=[]
    for name,unit in UNITS.items():
        movements=[r for r in rows if r["kind"] in ("Receive","Allocate","Use") and item_of(r)==name]
        def quantity(kind):
            return sum(r["amount"] for r in movements if r["kind"]==kind)
        received=quantity("Receive")
        allocated=quantity("Allocate")
        used=quantity("Use")
        remaining=received-allocated if central else received+allocated-used
        items.append(dict(item=name,unit=unit,received=received,allocated=allocated,used=used,remaining=remaining,
                          cost=total([r for r in movements if r["kind"]=="Use" and "cost" in r],"cost")))
    return items

def batches(rows,item,amount,central=False):
    """Consume the oldest available batches, preserving cost across allocations."""
    stock_in=("Receive",) if central else ("Receive","Allocate")
    stock_out="Allocate" if central else "Use"
    skip=sum(r["amount"] for r in rows if r["kind"]==stock_out and item_of(r)==item)
    for row in rows:
        if row["kind"] not in stock_in or item_of(row)!=item:continue
        for batch in row.get("batches",[row]):
            available=max(0,batch["amount"]-skip)
            skip=max(0,skip-batch["amount"])
            take=min(amount,available)
            if take:
                yield dict(amount=take,price=batch.get("price"))
                amount-=take
            if not amount:return
