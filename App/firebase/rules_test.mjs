// Checks firestore.rules against the reads and writes StudyService makes,
// and against what a participant or outsider must not do. Run: npm test
import { readFileSync } from 'node:fs';
import {
  initializeTestEnvironment, assertSucceeds, assertFails,
} from '@firebase/rules-unit-testing';
import {
  doc, getDoc, setDoc, updateDoc, deleteDoc, writeBatch, collection, query, where, getDocs,
  serverTimestamp, arrayUnion,
} from 'firebase/firestore';

const rules = readFileSync(new URL('./firestore.rules', import.meta.url), 'utf8');
const env = await initializeTestEnvironment({
  projectId: 'demo-opengut',
  firestore: { rules, host: '127.0.0.1', port: 8080 },
});

let failures = 0;
async function check(name, p) {
  try { await p; console.log('ok   ', name); } catch (e) { failures++; console.log('FAIL ', name, '-', e.message); }
}

const db = (uid) => env.authenticatedContext(uid).firestore();
const anon = env.unauthenticatedContext().firestore();

// createOrganization (owner "own")
async function createOrg(d, uid, orgId, code) {
  const b = writeBatch(d);
  b.set(doc(d, 'organizations', orgId), { name: 'Pilot', ownerId: uid, joinCode: code, options: {}, createdAt: serverTimestamp() });
  b.set(doc(d, 'organizations', orgId, 'members', uid), { role: 'owner', participantId: 'OWNER', joinCode: code, joinedAt: serverTimestamp(), customOptions: {} });
  b.set(doc(d, 'organizations', orgId, 'members', uid, 'private', 'profile'), { name: 'Owner', email: 'o@x' });
  b.set(doc(d, 'joinCodes', code), { orgId });
  b.set(doc(d, 'users', uid), { orgId });
  return b.commit();
}
// joinOrganization (participant)
async function join(d, uid, orgId, code) {
  const b = writeBatch(d);
  b.set(doc(d, 'organizations', orgId, 'members', uid), { role: 'participant', participantId: 'P-' + uid, joinCode: code, joinedAt: serverTimestamp(), customOptions: {} });
  b.set(doc(d, 'organizations', orgId, 'members', uid, 'private', 'profile'), { name: uid, email: uid + '@x' });
  b.set(doc(d, 'users', uid), { orgId });
  return b.commit();
}
const session = (uid) => ({ userId: uid, participantId: 'P-' + uid, deviceName: 'OpenGUT', startedAt: new Date(), endedAt: null, durationSec: null, posture: 'Sitting', meal: null, moods: [], notes: '', createdAt: serverTimestamp() });

const own = db('own'), pa = db('pa'), pb = db('pb'), eve = db('eve');

await check('owner creates a study', assertSucceeds(createOrg(own, 'own', 'org1', 'ABC234')));
await check('nobody signed out reads a code', assertFails(getDoc(doc(anon, 'joinCodes', 'ABC234'))));
await check('signed-in user looks up a code', assertSucceeds(getDoc(doc(pa, 'joinCodes', 'ABC234'))));
await check('code lookup for a free code', assertSucceeds(getDoc(doc(pa, 'joinCodes', 'ZZZZZZ'))));
await check('nobody lists the codes', assertFails(getDocs(collection(pa, 'joinCodes'))));
await check('eve cannot take over the study as owner', assertFails(createOrg(eve, 'eve', 'org1', 'EVE234')));
await check('eve cannot join with a wrong code', assertFails(join(eve, 'eve', 'org1', 'WRONG1')));
await check('eve cannot join as admin', assertFails(setDoc(doc(eve, 'organizations', 'org1', 'members', 'eve'), { role: 'admin', participantId: 'x', joinCode: 'ABC234', joinedAt: serverTimestamp(), customOptions: {} })));
await check('eve (not a member) cannot read the study', assertFails(getDoc(doc(eve, 'organizations', 'org1'))));
await check('participant A reads own member doc before joining', assertSucceeds(getDoc(doc(pa, 'organizations', 'org1', 'members', 'pa'))));
await check('participant A joins', assertSucceeds(join(pa, 'pa', 'org1', 'ABC234')));
await check('participant B joins', assertSucceeds(join(pb, 'pb', 'org1', 'ABC234')));
await check('A reads the study', assertSucceeds(getDoc(doc(pa, 'organizations', 'org1'))));
await check('A reads own member doc', assertSucceeds(getDoc(doc(pa, 'organizations', 'org1', 'members', 'pa'))));
await check('A cannot read B member doc', assertFails(getDoc(doc(pa, 'organizations', 'org1', 'members', 'pb'))));
await check('A cannot read B profile', assertFails(getDoc(doc(pa, 'organizations', 'org1', 'members', 'pb', 'private', 'profile'))));
await check('A cannot list members', assertFails(getDocs(collection(pa, 'organizations', 'org1', 'members'))));
await check('A cannot make itself admin', assertFails(updateDoc(doc(pa, 'organizations', 'org1', 'members', 'pa'), { role: 'admin' })));
await check('A cannot rename its participant ID', assertFails(updateDoc(doc(pa, 'organizations', 'org1', 'members', 'pa'), { participantId: 'P999' })));
await check('A adds a custom option', assertSucceeds(updateDoc(doc(pa, 'organizations', 'org1', 'members', 'pa'), { 'customOptions.mood': arrayUnion('Sleepy') })));
await check('A cannot rename the study', assertFails(updateDoc(doc(pa, 'organizations', 'org1'), { name: 'Mine' })));

await check('A starts a session', assertSucceeds(setDoc(doc(pa, 'organizations', 'org1', 'sessions', 's1'), session('pa'))));
await check('A cannot log a session as B', assertFails(setDoc(doc(pa, 'organizations', 'org1', 'sessions', 's2'), session('pb'))));
await check('B starts a session', assertSucceeds(setDoc(doc(pb, 'organizations', 'org1', 'sessions', 's3'), session('pb'))));
await check('A adds a change', assertSucceeds(updateDoc(doc(pa, 'organizations', 'org1', 'sessions', 's1'), { changes: arrayUnion({ offsetSec: 5, kind: 'comment', comment: 'cramps' }) })));
await check('A ends the session and adds the file', assertSucceeds(updateDoc(doc(pa, 'organizations', 'org1', 'sessions', 's1'), { endedAt: new Date(), durationSec: 60, phoneFile: 'REC/rec0001.wav' })));
await check('A cannot reassign its session to B', assertFails(updateDoc(doc(pa, 'organizations', 'org1', 'sessions', 's1'), { userId: 'pb' })));
await check('A cannot edit B session', assertFails(updateDoc(doc(pa, 'organizations', 'org1', 'sessions', 's3'), { notes: 'x' })));
await check('A lists own sessions (mySessions)', assertSucceeds(getDocs(query(collection(pa, 'organizations', 'org1', 'sessions'), where('userId', '==', 'pa')))));
await check('A finds a session by file (addAnalysis)', assertSucceeds(getDocs(query(collection(pa, 'organizations', 'org1', 'sessions'), where('userId', '==', 'pa'), where('phoneFile', '==', 'REC/rec0001.wav')))));
await check('A adds the analysis', assertSucceeds(updateDoc(doc(pa, 'organizations', 'org1', 'sessions', 's1'), { detection: { events: 140, perMinute: 43.8, analysedSec: 192, byType: { SB: 100 }, source: 'board', at: serverTimestamp() } })));
await check('A cannot list all sessions', assertFails(getDocs(collection(pa, 'organizations', 'org1', 'sessions'))));
await check('A cannot read B session', assertFails(getDoc(doc(pa, 'organizations', 'org1', 'sessions', 's3'))));
await check('A cannot delete its session', assertFails(deleteDoc(doc(pa, 'organizations', 'org1', 'sessions', 's1'))));

await check('owner lists members', assertSucceeds(getDocs(collection(own, 'organizations', 'org1', 'members'))));
await check('owner reads a profile', assertSucceeds(getDoc(doc(own, 'organizations', 'org1', 'members', 'pa', 'private', 'profile'))));
await check('owner lists all sessions', assertSucceeds(getDocs(collection(own, 'organizations', 'org1', 'sessions'))));
await check('owner renames participant A', assertSucceeds(updateDoc(doc(own, 'organizations', 'org1', 'members', 'pa'), { participantId: 'P001' })));
await check('owner makes B an admin', assertSucceeds(updateDoc(doc(own, 'organizations', 'org1', 'members', 'pb'), { role: 'admin' })));
await check('owner cannot make B owner', assertFails(updateDoc(doc(own, 'organizations', 'org1', 'members', 'pb'), { role: 'owner' })));
await check('owner edits options and name', assertSucceeds(updateDoc(doc(own, 'organizations', 'org1'), { name: 'Pilot 2', options: { mood: ['Calm'] } })));
await check('owner cannot change the join code', assertFails(updateDoc(doc(own, 'organizations', 'org1'), { joinCode: 'NEW234' })));
await check('owner cannot hand the study over', assertFails(updateDoc(doc(own, 'organizations', 'org1'), { ownerId: 'pb' })));
await check('admin B lists all sessions', assertSucceeds(getDocs(collection(pb, 'organizations', 'org1', 'sessions'))));
await check('admin B cannot remove the owner', assertFails(deleteDoc(doc(pb, 'organizations', 'org1', 'members', 'own'))));
await check('admin B cannot demote the owner', assertFails(updateDoc(doc(pb, 'organizations', 'org1', 'members', 'own'), { role: 'participant' })));
await check('admin B deletes a session log', assertSucceeds(deleteDoc(doc(pb, 'organizations', 'org1', 'sessions', 's1'))));
await check('owner removes participant A', assertSucceeds(deleteDoc(doc(own, 'organizations', 'org1', 'members', 'pa'))));
await check('removed A cannot read the study', assertFails(getDoc(doc(pa, 'organizations', 'org1'))));
await check('removed A cannot log sessions', assertFails(setDoc(doc(pa, 'organizations', 'org1', 'sessions', 's9'), session('pa'))));
await check('A leaves (deletes users doc)', assertSucceeds(deleteDoc(doc(pa, 'users', 'pa'))));
await check('A rejoins with the code', assertSucceeds(join(pa, 'pa', 'org1', 'ABC234')));
await check('eve cannot read A users doc', assertFails(getDoc(doc(eve, 'users', 'pa'))));

// App-Study's firmware releases: read-only for signed-in users.
await env.withSecurityRulesDisabled(async (c) => {
  await setDoc(doc(c.firestore(), 'firmware', 'latest'), { version: '1.0.0' });
  await setDoc(doc(c.firestore(), 'firmware_releases', '1.0.0'), { url: 'x' });
});
await check('signed-in user reads the firmware release', assertSucceeds(getDoc(doc(pa, 'firmware', 'latest'))));
await check('signed-in user reads a firmware version', assertSucceeds(getDoc(doc(eve, 'firmware_releases', '1.0.0'))));
await check('nobody signed out reads the firmware release', assertFails(getDoc(doc(anon, 'firmware', 'latest'))));
await check('owner cannot write a firmware release', assertFails(setDoc(doc(own, 'firmware', 'latest'), { version: '9.9.9' })));
await check('eve cannot add a firmware version', assertFails(setDoc(doc(eve, 'firmware_releases', '9.9.9'), { url: 'evil' })));

await env.cleanup();
console.log(failures ? `${failures} FAILED` : 'all passed');
process.exit(failures ? 1 : 0);
