import os, socket, threading, time, json, ssl, urllib.request, urllib.error, subprocess, sys, signal
from urllib.parse import quote
import psycopg2
from psycopg2 import pool as pgpool
from flask import Flask, request
from flask_cors import CORS

signal.signal(signal.SIGCHLD, signal.SIG_IGN)
APP_VERSION = os.environ.get('APP_VERSION', 'v6')
CANARY_VERSION = 'v7'

app = Flask(__name__)
CORS(app)

DB = dict(
    host=os.environ.get('DB_HOST', 'postgres'),
    dbname=os.environ.get('DB_NAME', 'taskpilot'),
    user=os.environ.get('DB_USER', 'taskpilot'),
    password=os.environ.get('DB_PASSWORD', 'taskpilot'),
    connect_timeout=3,
)

_db_pool = None
_db_pool_lock = threading.Lock()

def _get_pool():
    global _db_pool
    if _db_pool is None:
        with _db_pool_lock:
            if _db_pool is None:
                _db_pool = pgpool.ThreadedConnectionPool(1, 4, **DB)
    return _db_pool

def get_conn():
    return _get_pool().getconn()

def put_conn(conn, close=False):
    try:
        _get_pool().putconn(conn, close=close)
    except Exception:
        pass

def init_db():
    for _ in range(30):
        conn = None
        try:
            conn = get_conn()
            cur = conn.cursor()
            cur.execute('CREATE TABLE IF NOT EXISTS tasks (id SERIAL PRIMARY KEY, text TEXT NOT NULL, created_at TIMESTAMP DEFAULT NOW(), pod_name TEXT)')
            conn.commit(); cur.close(); put_conn(conn)
            print("DB ready"); return
        except Exception as e:
            print(f"DB wait: {e}")
            if conn is not None: put_conn(conn, close=True)
            time.sleep(2)
    raise RuntimeError("DB never ready")

_k8s_token = None
_k8s_ctx = None
_k8s_auth_lock = threading.Lock()

def _k8s_auth():
    global _k8s_token, _k8s_ctx
    if _k8s_token is None:
        with _k8s_auth_lock:
            if _k8s_token is None:
                _k8s_token = open('/var/run/secrets/kubernetes.io/serviceaccount/token').read()
                _k8s_ctx = ssl.create_default_context(cafile='/var/run/secrets/kubernetes.io/serviceaccount/ca.crt')
    return _k8s_ctx, _k8s_token

def _k8s_url(path):
    host = os.environ.get('KUBERNETES_SERVICE_HOST', 'kubernetes.default.svc')
    port = os.environ.get('KUBERNETES_SERVICE_PORT', '443')
    return f'https://{host}:{port}{path}'

def k8s_get(path, timeout=2.5):
    ctx, tok = _k8s_auth()
    req = urllib.request.Request(_k8s_url(path), headers={'Authorization': f'Bearer {tok}'})
    return json.loads(urllib.request.urlopen(req, context=ctx, timeout=timeout).read())

def k8s_post(path, body, timeout=6.0):
    ctx, tok = _k8s_auth()
    data = json.dumps(body).encode()
    req = urllib.request.Request(_k8s_url(path), data=data, method='POST',
        headers={'Authorization': f'Bearer {tok}', 'Content-Type': 'application/json'})
    try:
        resp = urllib.request.urlopen(req, context=ctx, timeout=timeout).read()
        return json.loads(resp) if resp else {'ok': True}
    except urllib.error.HTTPError as e:
        msg = e.read().decode()[:300]
        if e.code == 409:
            return {'ok': True, 'existing': True}
        return {'error': f'HTTP {e.code}: {msg}'}

def k8s_patch(path, body, content_type='application/strategic-merge-patch+json', timeout=4.0):
    ctx, tok = _k8s_auth()
    data = json.dumps(body).encode()
    req = urllib.request.Request(_k8s_url(path), data=data, method='PATCH',
        headers={'Authorization': f'Bearer {tok}', 'Content-Type': content_type})
    try:
        resp = urllib.request.urlopen(req, context=ctx, timeout=timeout).read()
        return json.loads(resp) if resp else {'ok': True}
    except urllib.error.HTTPError as e:
        return {'error': f'HTTP {e.code}: {e.read().decode()[:200]}'}

def k8s_delete(path, timeout=4.0):
    ctx, tok = _k8s_auth()
    req = urllib.request.Request(_k8s_url(path), method='DELETE', headers={'Authorization': f'Bearer {tok}'})
    try:
        resp = urllib.request.urlopen(req, context=ctx, timeout=timeout).read()
        return json.loads(resp) if resp else {'ok': True}
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return {'ok': True, 'notFound': True}
        return {'error': f'HTTP {e.code}: {e.read().decode()[:200]}'}

def parse_cpu(v):
    if v.endswith('n'): return int(v[:-1])/1e6
    if v.endswith('m'): return float(v[:-1])
    return float(v)*1000

def parse_mem(v):
    if v.endswith('Ki'): return int(v[:-2])/1024
    if v.endswith('Mi'): return float(v[:-2])
    if v.endswith('Gi'): return float(v[:-2])*1024
    return float(v)/(1024*1024)

def pod_version(pod_obj):
    try:
        return pod_obj['spec']['containers'][0]['image'].split(':')[-1]
    except Exception:
        return 'unknown'

@app.route('/api/health')
def health():
    return {'ok': True, 'pod': socket.gethostname(), 'version': APP_VERSION}

@app.route('/api/tasks', methods=['GET'])
def list_tasks():
    conn = None
    try:
        conn = get_conn(); cur = conn.cursor()
        cur.execute('SELECT id, text, created_at, pod_name FROM tasks ORDER BY id DESC')
        rows = cur.fetchall(); cur.close(); conn.commit(); put_conn(conn)
        return {'pod': socket.gethostname(), 'version': APP_VERSION,
                'tasks': [{'id': r[0], 'text': r[1], 'created_at': r[2].isoformat(), 'pod_name': r[3]} for r in rows]}
    except Exception as e:
        if conn is not None: put_conn(conn, close=True)
        return {'error': str(e)}, 500

@app.route('/api/tasks', methods=['POST'])
def create_task():
    d = request.get_json() or {}
    text = (d.get('text') or '').strip()
    if not text: return {'error': 'text required'}, 400
    conn = None
    try:
        conn = get_conn(); cur = conn.cursor()
        cur.execute('INSERT INTO tasks (text, pod_name) VALUES (%s, %s) RETURNING id, created_at', (text, socket.gethostname()))
        r = cur.fetchone(); conn.commit(); cur.close(); put_conn(conn)
        return {'id': r[0], 'text': text, 'created_at': r[1].isoformat(), 'pod_name': socket.gethostname()}, 201
    except Exception as e:
        if conn is not None: put_conn(conn, close=True)
        return {'error': str(e)}, 500

@app.route('/api/tasks', methods=['DELETE'])
def clear_tasks():
    conn = None
    try:
        conn = get_conn(); cur = conn.cursor()
        cur.execute('TRUNCATE tasks RESTART IDENTITY')
        conn.commit(); cur.close(); put_conn(conn)
        return {'cleared': True, 'pod': socket.gethostname()}
    except Exception as e:
        if conn is not None: put_conn(conn, close=True)
        return {'error': str(e)}, 500

_burn_lock = threading.Lock()
_burn_active = 0
MAX_BURNS = 2

@app.route('/api/burn')
def burn():
    global _burn_active
    try: seconds = float(request.args.get('seconds', 1))
    except Exception: seconds = 1.0
    seconds = max(0.1, min(seconds, 2.0))
    with _burn_lock:
        if _burn_active >= MAX_BURNS:
            return {'pod': socket.gethostname(), 'burned': 0, 'status': 'busy'}
        _burn_active += 1
    code = f"import time; end=time.time()+{seconds}; x=0\nwhile time.time()<end: x+=sum(range(1000))"
    def runner():
        global _burn_active
        try:
            subprocess.run([sys.executable, "-c", code], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=seconds+1)
        finally:
            with _burn_lock:
                _burn_active = max(0, _burn_active - 1)
    threading.Thread(target=runner, daemon=True).start()
    return {'pod': socket.gethostname(), 'burned': seconds, 'status': 'started'}

@app.route('/api/panic')
def panic():
    pod = socket.gethostname()
    def delete_self():
        try:
            ctx, tok = _k8s_auth()
            req = urllib.request.Request(_k8s_url(f'/api/v1/namespaces/default/pods/{pod}'), method='DELETE', headers={'Authorization': f'Bearer {tok}'})
            urllib.request.urlopen(req, context=ctx, timeout=2).read()
        except Exception as e:
            print("delete_self error:", e)
        os._exit(1)
    threading.Timer(0.25, delete_self).start()
    return pod

@app.route('/api/deploy')
def deploy():
    target = request.args.get('version', 'v7')
    if target not in ('v6', 'v7'):
        return {'error': 'only v6/v7 allowed'}, 400
    image = f'taskpilot-api:{target}'
    res = k8s_patch('/apis/apps/v1/namespaces/default/deployments/api',
                    {'spec': {'template': {'spec': {'containers': [{'name': 'api', 'image': image}]}}}})
    if 'error' in res:
        return res, 500
    return {'target': target, 'image': image, 'status': 'patch sent', 'served_by': socket.gethostname()}

def _canary_deployment_body():
    return {
        'apiVersion': 'apps/v1', 'kind': 'Deployment',
        'metadata': {'name': 'api-canary', 'namespace': 'default', 'labels': {'app': 'api-canary'}},
        'spec': {
            'replicas': 1,
            'selector': {'matchLabels': {'app': 'api-canary'}},
            'template': {
                'metadata': {'labels': {'app': 'api-canary'}},
                'spec': {
                    'serviceAccountName': 'taskpilot-api',
                    'containers': [{
                        'name': 'api',
                        'image': f'taskpilot-api:{CANARY_VERSION}',
                        'imagePullPolicy': 'Never',
                        'env': [
                            {'name': 'DB_HOST', 'valueFrom': {'secretKeyRef': {'name': 'taskpilot-db', 'key': 'DB_HOST'}}},
                            {'name': 'DB_NAME', 'valueFrom': {'secretKeyRef': {'name': 'taskpilot-db', 'key': 'DB_NAME'}}},
                            {'name': 'DB_USER', 'valueFrom': {'secretKeyRef': {'name': 'taskpilot-db', 'key': 'DB_USER'}}},
                            {'name': 'DB_PASSWORD', 'valueFrom': {'secretKeyRef': {'name': 'taskpilot-db', 'key': 'DB_PASSWORD'}}},
                        ],
                        'ports': [{'containerPort': 8000}],
                        'resources': {'requests': {'memory': '128Mi', 'cpu': '100m'}, 'limits': {'memory': '256Mi', 'cpu': '400m'}},
                        'readinessProbe': {'httpGet': {'path': '/api/health', 'port': 8000}, 'initialDelaySeconds': 5, 'periodSeconds': 3},
                        'livenessProbe': {'httpGet': {'path': '/api/health', 'port': 8000}, 'initialDelaySeconds': 30, 'periodSeconds': 10},
                    }],
                },
            },
        },
    }

def _canary_service_body():
    return {
        'apiVersion': 'v1', 'kind': 'Service',
        'metadata': {'name': 'api-canary', 'namespace': 'default'},
        'spec': {'selector': {'app': 'api-canary'}, 'ports': [{'port': 80, 'targetPort': 8000}]},
    }

def _canary_ingress_body(weight):
    return {
        'apiVersion': 'networking.k8s.io/v1', 'kind': 'Ingress',
        'metadata': {
            'name': 'api-canary-ingress', 'namespace': 'default',
            'annotations': {
                'nginx.ingress.kubernetes.io/canary': 'true',
                'nginx.ingress.kubernetes.io/canary-weight': str(weight),
            },
        },
        'spec': {
            'ingressClassName': 'nginx',
            'rules': [{'http': {'paths': [{
                'path': '/api', 'pathType': 'Prefix',
                'backend': {'service': {'name': 'api-canary', 'port': {'number': 80}}},
            }]}}],
        },
    }

@app.route('/api/canary/start', methods=['POST'])
def canary_start():
    weight = int(request.args.get('weight', 10))
    if weight not in (10, 20): weight = 10
    r1 = k8s_post('/apis/apps/v1/namespaces/default/deployments', _canary_deployment_body())
    if 'error' in r1: return {'step': 'deployment', **r1}, 500
    r2 = k8s_post('/api/v1/namespaces/default/services', _canary_service_body())
    if 'error' in r2: return {'step': 'service', **r2}, 500
    r3 = k8s_post('/apis/networking.k8s.io/v1/namespaces/default/ingresses', _canary_ingress_body(weight))
    if 'error' in r3: return {'step': 'ingress', **r3}, 500
    return {'status': 'started', 'weight': weight, 'canary_version': CANARY_VERSION, 'served_by': socket.gethostname()}

@app.route('/api/canary/weight', methods=['POST'])
def canary_weight():
    w = int(request.args.get('w', 20))
    if w not in (10, 20): return {'error': 'weight must be 10 or 20'}, 400
    r = k8s_patch('/apis/networking.k8s.io/v1/namespaces/default/ingresses/api-canary-ingress',
                  {'metadata': {'annotations': {'nginx.ingress.kubernetes.io/canary-weight': str(w)}}},
                  content_type='application/merge-patch+json')
    if 'error' in r: return r, 500
    return {'status': 'weight updated', 'weight': w, 'served_by': socket.gethostname()}

@app.route('/api/canary/abort', methods=['POST'])
def canary_abort():
    d1 = k8s_delete('/apis/networking.k8s.io/v1/namespaces/default/ingresses/api-canary-ingress')
    d2 = k8s_delete('/api/v1/namespaces/default/services/api-canary')
    d3 = k8s_delete('/apis/apps/v1/namespaces/default/deployments/api-canary')
    errs = [d for d in (d1, d2, d3) if 'error' in d]
    if errs: return {'errors': errs}, 500
    return {'status': 'aborted', 'served_by': socket.gethostname()}

@app.route('/api/canary/promote', methods=['POST'])
def canary_promote():
    r1 = k8s_patch('/apis/apps/v1/namespaces/default/deployments/api',
                   {'spec': {'template': {'spec': {'containers': [{'name': 'api', 'image': f'taskpilot-api:{CANARY_VERSION}'}]}}}})
    if 'error' in r1: return {'step': 'patch main deployment', **r1}, 500
    k8s_delete('/apis/networking.k8s.io/v1/namespaces/default/ingresses/api-canary-ingress')
    k8s_delete('/api/v1/namespaces/default/services/api-canary')
    k8s_delete('/apis/apps/v1/namespaces/default/deployments/api-canary')
    return {'status': 'promoted', 'stable_version': CANARY_VERSION, 'served_by': socket.gethostname()}

_metrics_cache = {'ts': 0, 'data': None}
_metrics_cache_lock = threading.Lock()
_metrics_compute_lock = threading.Lock()

def _compute_metrics():
    sel = quote('app in (api,api-canary)')
    all_items = k8s_get(f'/api/v1/namespaces/default/pods?labelSelector={sel}')['items']
    items = []; terminating = 0
    for it in all_items:
        md = it.get('metadata', {}); st = it.get('status', {})
        if md.get('deletionTimestamp') or st.get('phase') not in ('Running', 'Pending'):
            terminating += 1; continue
        items.append(it)
    usage = {}
    try:
        for item in k8s_get(f'/apis/metrics.k8s.io/v1beta1/namespaces/default/pods?labelSelector={sel}')['items']:
            n = item['metadata']['name']
            usage[n] = {
                'cpu_m': round(sum(parse_cpu(x['usage']['cpu']) for x in item['containers']), 1),
                'mem_mb': round(sum(parse_mem(x['usage']['memory']) for x in item['containers']), 1)
            }
    except Exception:
        pass
    pod_list = []; stable_count = 0; canary_count = 0
    for it in items:
        n = it['metadata']['name']
        labels = it.get('metadata', {}).get('labels', {}) or {}
        role = 'canary' if labels.get('app') == 'api-canary' else 'stable'
        if role == 'canary': canary_count += 1
        else: stable_count += 1
        pod_list.append({
            'name': n, 'role': role, 'version': pod_version(it),
            'cpu_m': usage.get(n, {}).get('cpu_m', 0),
            'mem_mb': usage.get(n, {}).get('mem_mb', 0)
        })
    hpa = {'min': 2, 'max': 5, 'current': stable_count, 'desired': stable_count, 'target_pct': 50}
    try:
        h = k8s_get('/apis/autoscaling/v2/namespaces/default/horizontalpodautoscalers/taskpilot-api')
        hpa = {'min': h['spec']['minReplicas'], 'max': h['spec']['maxReplicas'],
               'current': h['status'].get('currentReplicas', stable_count),
               'desired': h['status'].get('desiredReplicas', stable_count),
               'target_pct': h['spec']['metrics'][0]['resource']['target']['averageUtilization']}
    except Exception:
        pass
    desired_version = 'unknown'
    try:
        dep = k8s_get('/apis/apps/v1/namespaces/default/deployments/api')
        desired_version = dep['spec']['template']['spec']['containers'][0]['image'].split(':')[-1]
    except Exception:
        pass
    canary_state = {'active': False, 'weight': 0, 'pods': canary_count, 'version': None}
    try:
        ing = k8s_get('/apis/networking.k8s.io/v1/namespaces/default/ingresses/api-canary-ingress')
        w = int(ing['metadata'].get('annotations', {}).get('nginx.ingress.kubernetes.io/canary-weight', '0'))
        canary_state = {'active': True, 'weight': w, 'pods': canary_count, 'version': CANARY_VERSION}
    except Exception:
        if canary_count > 0:
            canary_state = {'active': True, 'weight': 0, 'pods': canary_count, 'version': CANARY_VERSION}
    avg_cpu = sum(p['cpu_m'] for p in pod_list)/max(len(pod_list), 1)
    avg_mem = sum(p['mem_mb'] for p in pod_list)/max(len(pod_list), 1)
    return {
        'serving_pod': socket.gethostname(), 'serving_version': APP_VERSION,
        'desired_version': desired_version,
        'pod_count': len(pod_list), 'stable_count': stable_count, 'terminating': terminating,
        'avg_cpu_m': round(avg_cpu, 1), 'avg_mem_mb': round(avg_mem, 1),
        'hpa': hpa, 'pods': pod_list, 'canary': canary_state,
    }

@app.route('/api/metrics')
def metrics():
    now = time.time()
    with _metrics_cache_lock:
        if _metrics_cache['data'] is not None and now - _metrics_cache['ts'] < 1.2:
            return _metrics_cache['data']
    with _metrics_compute_lock:
        now = time.time()
        with _metrics_cache_lock:
            if _metrics_cache['data'] is not None and now - _metrics_cache['ts'] < 1.2:
                return _metrics_cache['data']
        try:
            result = _compute_metrics()
            with _metrics_cache_lock:
                _metrics_cache['ts'] = time.time()
                _metrics_cache['data'] = result
            return result
        except Exception as e:
            return {'error': str(e)}, 500

if __name__ == '__main__':
    init_db()
    app.run(host='0.0.0.0', port=8000, threaded=True)
