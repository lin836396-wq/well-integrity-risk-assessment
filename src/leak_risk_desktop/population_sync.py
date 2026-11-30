"""Reconcile editable population settings only; frozen requests are never edited."""

def population_basis(obj):
    return obj.object_id,obj.total,obj.x,obj.y,obj.polygons

def plan_basis(plan):
    if plan is None:return None
    data=plan.model_dump(mode='json') if hasattr(plan,'model_dump') else plan
    from copy import deepcopy
    data=deepcopy(data)
    for obj in data.get('objects',[]):
        obj.pop('name',None);obj.pop('source_version',None)
    for allocation in data.get('allocations',[]):
        allocation['source'].pop('name',None);allocation['source'].pop('source_version',None)
    return data

def target_basis(target):
    data=target.model_dump(mode='json')
    for key in ('name','basis','population_source_version'):data.pop(key,None)
    return data


def reconcile_population(plan, objects, grid):
    current = {p.object_id: p for p in objects}
    previous = {p.object_id: p for p in plan.objects}
    kept, changes = [], []
    for allocation in plan.allocations:
        source = allocation.source
        latest = current.get(source.object_id)
        if latest is None:
            changes.append(dict(action='removed', object_id=source.object_id, name=source.name,
                                previous_allocation=allocation.model_dump(mode='json')))
        elif latest != source:
            if population_basis(latest)==population_basis(source):
                kept.append(allocation.model_copy(update={'source':latest}))
                continue
            changes.append(dict(action='needs_allocation',
                                object_id=source.object_id, name=latest.name,
                                previous_allocation=allocation.model_dump(mode='json')))
        else:
            kept.append(allocation)
    # New objects join the current inventory; no guessed names or ID migration.
    for oid in current.keys() - previous.keys():
        changes.append(dict(action='added', object_id=oid, name=current[oid].name))
    confirmed = plan.inventory_confirmed and current.keys() == previous.keys()
    return plan.model_copy(update={'objects':tuple(objects), 'allocations':tuple(kept),
                                   'inventory_confirmed':confirmed}), changes
