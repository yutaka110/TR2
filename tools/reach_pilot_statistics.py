"""Offline exact-binomial planning, not a live predictor; standard library only.

Paired interval uses simultaneous marginal bounds for discordant probabilities.
Bonferroni controls coverage despite dependence. Conservative, including at zero.
Power sums over random discordant counts: conditional exact McNemar test.
"""
import math

def pmf(n, p):
    if not isinstance(n, int) or n < 0 or not 0 <= p <= 1:
        raise ValueError('invalid binomial parameters')
    if p == 0: return [1.0]+[0.0]*n
    if p == 1: return [0.0]*n+[1.0]
    logs = [math.lgamma(n+1)-math.lgamma(k+1)-math.lgamma(n-k+1)+k*math.log(p)+(n-k)*math.log1p(-p) for k in range(n+1)]
    weights = [math.exp(v) for v in logs]
    norm = math.fsum(weights)
    return [v/norm for v in weights]

def cp_lower(k, n, alpha=.05):
    if n < 1 or not 0 <= k <= n or not 0 < alpha < 1: raise ValueError('invalid confidence inputs')
    if k == 0: return 0.0
    if k == n: return alpha**(1/n)
    lo, hi = 0., 1.
    for _ in range(55):
        mid = (lo+hi)/2
        if math.fsum(pmf(n, mid)[k:]) < alpha: lo = mid
        else: hi = mid
    return (lo+hi)/2

def cp_upper(k, n, alpha=.05):
    return 1-cp_lower(n-k, n, alpha)

def paired(wins, losses, n, alpha=.05):
    if wins < 0 or losses < 0 or wins+losses > n: raise ValueError('invalid paired counts')
    # Four marginal tails for a two-sided simultaneous 1-alpha interval.
    lower = cp_lower(wins, n, alpha/4)-cp_upper(losses, n, alpha/4)
    upper = cp_upper(wins, n, alpha/4)-cp_lower(losses, n, alpha/4)
    m = wins+losses
    return dict(n=n, wins=wins, losses=losses, discordance=m/n, difference=(wins-losses)/n,
        ci95_conservative=[lower, upper],
        one_sided_lower95=cp_lower(wins, n, alpha/2)-cp_upper(losses, n, alpha/2),
        exact_mcnemar_one_sided_p=math.fsum(pmf(m, .5)[wins:]) if m else 1.0)

def critical(m, alpha):
    probs = pmf(m, .5); tail = 0.; result = m+1
    for w in range(m, -1, -1):
        tail += probs[w]
        if tail <= alpha: result = w
        else: break
    return result

def exact_power(n, discordance, delta=.1, alpha=.05/3):
    if not 0 < delta <= discordance <= 1: raise ValueError('infeasible effect/discordance')
    conditional = (discordance+delta)/(2*discordance)
    return math.fsum(prob*math.fsum(pmf(m, conditional)[critical(m, alpha):])
        for m, prob in enumerate(pmf(n, discordance)) if prob > 1e-15)

def sample_size(discordant, n):
    q = max(.25, cp_upper(discordant, n, .05))
    table = [dict(n=count, power=exact_power(count, q)) for count in range(100, 1001, 100)]
    chosen = next((r['n'] for r in table if r['power'] >= .8), None)
    return dict(pilot_discordant=discordant, pilot_pairs=n, discordance_design=q,
        rule='max(0.25, one-sided 95% Clopper-Pearson upper); delta=.10; alpha=.05/3; power>=.80; grid100..1000',
        chosen_n=chosen, exact_power_table=table,
        limitation='conditional design, not assurance over future distribution shift; 10-point point target is not a 10-point lower confidence bound')

def tests():
    assert abs(math.fsum(pmf(1000, .5))-1) < 1e-12
    assert abs(cp_lower(10,10)-.05**.1) < 1e-12
    assert abs(cp_upper(0,10)-(1-.05**.1)) < 1e-12
    assert cp_lower(0,10) == 0 and cp_upper(10,10) == 1
    a = paired(0,0,10); assert a['ci95_conservative'][0] < 0 < a['ci95_conservative'][1]
    assert abs(paired(5,0,10)['exact_mcnemar_one_sided_p']-1/32) < 1e-12
    assert abs(paired(0,5,10)['exact_mcnemar_one_sided_p']-1) < 1e-12
    # Independent exhaustive enumeration of all pair outcomes for n=4.
    import itertools
    q, delta, alpha = .6, .2, .2
    probabilities = [(q+delta)/2, (q-delta)/2, 1-q]
    enumerated = 0.
    for outcome in itertools.product(range(3), repeat=4):
        w, l = outcome.count(0), outcome.count(1)
        p = sum(math.comb(w+l,k) for k in range(w,w+l+1))/2**(w+l)
        if p <= alpha: enumerated += math.prod(probabilities[o] for o in outcome)
    assert abs(enumerated-exact_power(4,q,delta,alpha)) < 1e-12
    return dict(passed=True, checks=8, scope='endpoints, nondegenerate zero-discordance CI, exact sign tail, independent enumeration of unconditional power')

if __name__ == '__main__':
    import json
    print(json.dumps(tests()))
