"""Waiting room for a full workspace pool: FIFO position, page rendering and admission.

The HTTP tests drive the real aiohttp application with the real TenantManager; only the
account backend, the tenant Host and the process launcher are synthetic.
"""
import asyncio
import importlib.util
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import patch

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

spec = importlib.util.spec_from_file_location(
    'queue_router', pathlib.Path(__file__).resolve().parents[1] / 'wuyu_tenant_router.py')
router = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = router
spec.loader.exec_module(router)

A = '11111111-1111-4111-8111-111111111111'
B = '22222222-2222-4222-8222-222222222222'
C = '33333333-3333-4333-8333-333333333333'
D = '44444444-4444-4444-8444-444444444444'
LEGACY = '55555555-5555-4555-8555-555555555555'

BROWSER = {'Accept': 'text/html,application/xhtml+xml'}


class Clock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class WaitRoomTests(unittest.TestCase):
    def room(self, capacity=2, in_use=2, keepalive=45.0):
        clock = Clock()
        room = router.WaitRoom(lambda: capacity, lambda: in_use, keepalive, clock)
        return room, clock

    def test_positions_are_first_in_first_out_and_advance_when_someone_leaves(self):
        room, _ = self.room()
        self.assertEqual((room.state(A)['position'], room.state(A)['ahead']), (1, 0))
        self.assertEqual((room.state(B)['position'], room.state(B)['ahead']), (2, 1))
        self.assertEqual((room.state(C)['position'], room.state(C)['ahead']), (3, 2))
        room.leave(B)
        self.assertEqual((room.state(C)['position'], room.state(C)['ahead']), (2, 1))
        self.assertEqual(room.state(C)['waiting'], 2)

    def test_polling_keeps_a_place_and_silence_releases_it(self):
        room, clock = self.room(keepalive=45.0)
        room.state(A)
        clock.advance(40)
        room.state(B)
        clock.advance(40)
        # A polled 40s ago: alive. B polled 0s ago: alive. But A stopped polling.
        clock.advance(10)
        self.assertEqual(room.state(B)['position'], 1)
        self.assertNotIn(A, room.waiting)
        clock.advance(46)
        self.assertEqual(room.state(C)['position'], 1)
        self.assertEqual(room.state(C)['waiting'], 1)

    def test_expired_entries_never_hold_the_front_of_the_queue(self):
        room, clock = self.room(keepalive=30.0)
        room.state(A)
        room.state(B)
        clock.advance(31)
        self.assertEqual(room.state(C)['position'], 1)

    def test_admission_needs_a_free_slot_and_a_front_position(self):
        room, _ = self.room(capacity=2, in_use=2)
        for ident in (A, B, C):
            room.state(ident)
        self.assertEqual(room.state(A)['admitted'], False)
        self.assertEqual(room.state(C)['free'], 0)
        room, _ = self.room(capacity=2, in_use=1)
        for ident in (A, B, C):
            room.state(ident)
        self.assertEqual(room.state(A)['admitted'], True)
        self.assertEqual(room.state(B)['admitted'], False)
        self.assertEqual(room.state(C)['admitted'], False)
        room, _ = self.room(capacity=4, in_use=0)
        for ident in (A, B, C):
            room.state(ident)
        self.assertTrue([room.state(x)['admitted'] for x in (A, B, C)] == [True, True, True])

    def test_state_carries_no_other_account_identity(self):
        room, _ = self.room()
        room.state(A)
        state = room.state(B)
        self.assertEqual(set(state), {'position', 'ahead', 'waiting', 'working', 'capacity', 'free', 'admitted'})
        self.assertNotIn(A, str(state))
        self.assertEqual(state['working'], 2)

    def test_invalid_configuration_is_rejected(self):
        for keepalive in (0, 9, 601, 'x', True):
            with self.assertRaises((ValueError, TypeError)):
                router.WaitRoom(lambda: 1, lambda: 0, keepalive)
        with self.assertRaises(TypeError):
            router.WaitRoom(None, lambda: 0)

    def test_free_never_goes_negative_when_usage_overshoots(self):
        room, _ = self.room(capacity=2, in_use=5)
        self.assertEqual(room.state(A)['free'], 0)
        self.assertEqual(room.state(A)['admitted'], False)


class QueueHTTPTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = pathlib.Path(self.temp.name)
        (root / 'seed').mkdir()
        identities = {'Bearer user-a': A, 'Bearer user-b': B, 'Bearer user-c': C, 'Bearer user-d': D}

        async def me(request):
            ident = identities.get(request.headers.get('Authorization'))
            if ident is None:
                return web.json_response({'error': {'code': 'TOKEN_INVALID'}}, status=401)
            return web.json_response({'success': True, 'data': {'id': ident, 'role': 'user'}})

        backend = web.Application()
        backend.router.add_get('/api/auth/me', me)
        self.auth_server = TestServer(backend)
        await self.auth_server.start_server()
        self.addAsyncCleanup(self.auth_server.close)

        async def home(request):
            return web.Response(text='fixture-host', content_type='text/html')

        host = web.Application()
        host.router.add_get('/', home)
        host.router.add_get('/api/session/list', home)
        self.host_server = TestServer(host)
        await self.host_server.start_server()
        self.addAsyncCleanup(self.host_server.close)

        (root / 'identity.key').write_text('f' * 64)
        self.config = {'tenant_root': str(root / 'accounts'), 'seed_dir': str(root / 'seed'),
            'legacy_user_id': LEGACY, 'max_tenants': 2, 'port_start': 33400,
            'public_origin': 'https://fixture.invalid', 'idle_seconds': 0,
            'backend_url': str(self.auth_server.make_url('')).rstrip('/'), 'max_body': 1024 * 1024,
            'identity_key_path': str(root / 'identity.key'), 'testing': True}
        self.manager = router.TenantManager(self.config)
        host_url = str(self.host_server.make_url('')).rstrip('/')

        async def launch(ident, token):
            directory = self.manager.root / ident
            (directory / 'home').mkdir(parents=True, exist_ok=True)
            (directory / 'workspace').mkdir(exist_ok=True)
            return router.Tenant(ident, host_url, host_url, directory / 'actor.jwt', 'fixture', str(directory))

        self.enterContext(patch.object(self.manager, '_launch', side_effect=launch))
        self.enterContext(patch.object(router, 'probe_workspace_port'))
        self.http = TestClient(TestServer(router.create_app(self.config, resolver=self.manager)))
        await self.http.start_server()
        self.addAsyncCleanup(self.http.close)

    async def fill(self, *tokens):
        for token in tokens:
            response = await self.http.get('/', headers={'Authorization': token, **BROWSER})
            self.assertEqual(response.status, 200, await response.text())
        self.assertEqual(len(self.manager.tenants), len(tokens))

    async def status(self, token):
        response = await self.http.get(router.QUEUE_STATUS_PATH,
            headers={'Authorization': token, 'Accept': 'application/json'})
        return response.status, (await response.json() if response.status == 200 else None)

    async def test_full_pool_shows_a_queue_page_instead_of_plain_text(self):
        await self.fill('Bearer user-a', 'Bearer user-b')
        response = await self.http.get('/', headers={'Authorization': 'Bearer user-c', **BROWSER})
        self.assertEqual(response.status, 503)
        self.assertEqual(response.headers['Content-Type'].split(';')[0], 'text/html')
        self.assertEqual(response.headers['Cache-Control'], 'no-store')
        self.assertEqual(response.headers['Retry-After'], '3')
        body = await response.text()
        self.assertIn('工作区已满', body)
        self.assertNotIn('__QUEUE__', body)  # the injected initial state replaced the marker
        self.assertIn('"position": 1', body)
        self.assertIn('"ahead": 0', body)
        self.assertIn('"capacity": 2', body)
        self.assertNotIn(B, body)  # another account's identity never reaches the page
        self.assertNotIn('Bearer', body)

    async def test_api_and_non_browser_callers_still_get_the_plain_service_error(self):
        await self.fill('Bearer user-a', 'Bearer user-b')
        api = await self.http.get('/api/session/list', headers={'Authorization': 'Bearer user-c'})
        self.assertEqual(api.status, 503)
        self.assertEqual(api.headers['Content-Type'].split(';')[0], 'text/plain')
        self.assertEqual((await api.text()).strip(), router.CAPACITY_TEXT)
        json_client = await self.http.get('/', headers={'Authorization': 'Bearer user-c',
            'Accept': 'application/json'})
        self.assertEqual(json_client.status, 503)
        self.assertEqual(json_client.headers['Content-Type'].split(';')[0], 'text/plain')

    async def test_queue_status_requires_authentication(self):
        response = await self.http.get(router.QUEUE_STATUS_PATH, headers={'Accept': 'application/json'})
        self.assertEqual(response.status, 401)
        response = await self.http.get(router.QUEUE_STATUS_PATH,
            headers={'Authorization': 'Bearer not-a-user', 'Accept': 'application/json'})
        self.assertEqual(response.status, 401)

    async def test_positions_are_fifo_and_advance_as_the_queue_drains(self):
        await self.fill('Bearer user-a', 'Bearer user-b')
        await self.http.get('/', headers={'Authorization': 'Bearer user-c', **BROWSER})
        await self.http.get('/', headers={'Authorization': 'Bearer user-d', **BROWSER})
        code, c = await self.status('Bearer user-c')
        self.assertEqual(code, 200)
        self.assertEqual((c['position'], c['ahead'], c['waiting'], c['free'], c['admitted']), (1, 0, 2, 0, False))
        code, d = await self.status('Bearer user-d')
        self.assertEqual((d['position'], d['ahead']), (2, 1))
        self.assertEqual(d['working'], 2)
        self.assertEqual(d['capacity'], 2)
        self.manager.tenants.pop(A)
        code, d = await self.status('Bearer user-d')
        self.assertEqual((d['position'], d['free'], d['admitted']), (2, 1, False))
        code, c = await self.status('Bearer user-c')
        self.assertEqual((c['admitted'], c['free']), (True, 1))
        code, d = await self.status('Bearer user-d')
        self.assertEqual((d['position'], d['ahead'], d['admitted']), (1, 0, True))

    async def test_admitted_account_really_enters_after_reloading(self):
        await self.fill('Bearer user-a', 'Bearer user-b')
        queued = await self.http.get('/', headers={'Authorization': 'Bearer user-c', **BROWSER})
        self.assertEqual(queued.status, 503)
        self.assertNotIn(C, self.manager.tenants)
        self.manager.tenants.pop(A)
        code, state = await self.status('Bearer user-c')
        self.assertTrue(state['admitted'])
        reload = await self.http.get('/', headers={'Authorization': 'Bearer user-c', **BROWSER})
        self.assertEqual(reload.status, 200)
        self.assertEqual(await reload.text(), 'fixture-host')
        self.assertIn(C, self.manager.tenants)

    async def test_queue_page_polls_the_path_the_deployed_page_uses(self):
        await self.fill('Bearer user-a', 'Bearer user-b')
        body = await (await self.http.get('/', headers={'Authorization': 'Bearer user-c', **BROWSER})).text()
        self.assertIn("var statusUrl = base + 'queue/status';", body)
        self.assertIn("location.pathname.replace(/\\/?$/, '/')", body)
        self.assertEqual(router.QUEUE_STATUS_PATH, '/queue/status')

    async def test_status_of_a_waiting_account_does_not_create_a_workspace(self):
        await self.fill('Bearer user-a', 'Bearer user-b')
        await self.status('Bearer user-c')
        await self.status('Bearer user-c')
        self.assertNotIn(C, self.manager.tenants)
        self.assertEqual(len(self.manager.tenants), 2)

    async def test_open_slot_lets_a_new_arrival_straight_in(self):
        await self.fill('Bearer user-a')
        response = await self.http.get('/', headers={'Authorization': 'Bearer user-b', **BROWSER})
        self.assertEqual(response.status, 200)
        self.assertIn(B, self.manager.tenants)


if __name__ == '__main__':
    unittest.main()
