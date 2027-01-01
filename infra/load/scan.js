// The k6 test behind infra/load/run.sh (#536). It runs in pods inside the cluster.
import exec from 'k6/execution';
import http from 'k6/http';
import { sleep } from 'k6';
import { Counter } from 'k6/metrics';

// Written here, and never taken from a setting: this test can only send scans to the test namespace.
const API = 'http://artlens-api.artlens-test.svc.cluster.local:8001';

// The API allows 60 scans a minute for each key and 300 for each address. The test stays under both
// instead of changing them: every pod has its own address and its own keys.
const KEYS_PER_POD = 6;
const MAX_PER_POD = 4.5; // scans a second: 270 a minute for the address, 45 for each key

const steps = __ENV.STEPS.split(' ').map(Number); // scans a second, all pods together
const seconds = Number(__ENV.STEP_SECONDS);
const pods = Number(__ENV.PODS);
const pod = Number(__ENV.JOB_COMPLETION_INDEX);
if (!steps.every((rate) => rate > 0 && rate <= pods * MAX_PER_POD)) {
  throw new Error('a step is over what the API allows these pods');
}

const keys = open('/keys/keys').trim().split('\n').slice(pod * KEYS_PER_POD, (pod + 1) * KEYS_PER_POD);
if (keys.length !== KEYS_PER_POD) throw new Error('this pod has too few keys');
const photos = [];
for (let n = 0; n < Number(__ENV.PHOTOS); n += 1) photos.push(open(`/photos/${n}.jpg`, 'b'));

const failed = new Counter('failed');
const scenarios = {};
const thresholds = {};
steps.forEach((rate, n) => {
  scenarios[`step${n}`] = {
    // New scans keep coming at this rate even when the answers get slower, as visitors do.
    executor: 'constant-arrival-rate',
    rate,
    timeUnit: `${pods}s`,
    duration: `${seconds}s`,
    startTime: `${n * seconds}s`,
    preAllocatedVUs: 30,
    gracefulStop: '15s',
  };
  if (__ENV.STOP_ON_ERRORS === 'yes') {
    // A tenth of all the scans this pod sends in the step, and at least 5. A share of the scans so far
    // would stop the test when only the first scan of a step fails.
    const most = Math.max(5, Math.ceil((rate / pods) * seconds * 0.1));
    thresholds[`failed{scenario:step${n}}`] = [{ threshold: `count<${most}`, abortOnFail: true }];
  }
});

export const options = {
  scenarios,
  thresholds,
  setupTimeout: '120s',
  // A new connection for each scan, as from different phones. An old one would stay with one API copy.
  noVUConnectionReuse: true,
};

// All pods start together, so their steps add up.
export function setup() {
  sleep(Math.max(0, Number(__ENV.START_AT) - Date.now() / 1000));
}

export default function () {
  const number = exec.scenario.iterationInTest;
  const started = Date.now();
  const response = http.post(
    `${API}/v1/scan`,
    { image: http.file(photos[number % photos.length], 'scan.jpg', 'image/jpeg') },
    { headers: { 'X-API-Key': keys[number % keys.length] }, timeout: '15s' },
  );
  if (response.status !== 200) failed.add(1);
  const answer = response.status === 200 ? /"status":"(match|candidates|no_match)"/.exec(response.body) : null;
  // results.py reads these lines: step, start, milliseconds, HTTP status (0: no answer), result.
  console.log(
    `SCAN ${exec.scenario.name.slice(4)} ${started} ${Math.round(response.timings.duration)} ${response.status} ${answer ? answer[1] : '-'}`,
  );
}
