from .models import CloudImpact


def compute_impact(nodes, edges, focus, depth, incomplete=False):
    if depth not in range(1,6): raise ValueError('depth must be 1–5')
    known={n.key for n in nodes}
    if focus not in known: raise KeyError(focus)
    def walk(eligible):
        reverse={}
        for e in edges:
            if eligible(e) and e.source in known and e.target in known:
                reverse.setdefault(e.target,set()).add(e.source)
        visited={focus}; frontier={focus}
        for _ in range(depth):
            next_nodes={caller for key in frontier for caller in reverse.get(key,())}-visited
            visited.update(next_nodes); frontier=next_nodes
        return tuple(sorted(visited-{focus}))
    confirmed=walk(lambda e:e.provenance=='observed' and e.freshness=='fresh' and e.relation=='calls' and e.propagates_failure)
    potential=walk(lambda e:e.provenance=='configured' and e.relation in ('depends_on','runs_on') and e.propagates_failure)
    return CloudImpact(focus,depth,confirmed,potential,incomplete)
