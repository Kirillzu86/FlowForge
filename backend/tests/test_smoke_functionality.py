import os
import sys
from unittest.mock import patch

import pytest
from rest_framework.test import APIClient

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')

import django

django.setup()

from apps.credentials.models import Credential
from apps.executions.engine import WorkflowEngine
from apps.executions.models import WorkflowExecution
from apps.workflows.models import Workflow
from apps.workspaces.models import Workspace



@pytest.fixture
def api_client():
    return APIClient()


@pytest.mark.django_db
def test_health_check_endpoint(api_client):
    """Verify the service health check endpoint responds with 200 and healthy status."""
    response = api_client.get('/api/health/')
    assert response.status_code == 200
    data = response.json()
    assert data['status'] == 'healthy'
    assert data['service'] == 'flowforge-api'


@pytest.mark.django_db
def test_workspace_crud_api(api_client):
    """Verify full CRUD lifecycle for Workspaces."""
    create_resp = api_client.post(
        '/api/v1/workspaces/',
        {'name': 'CI Smoke Workspace', 'description': 'Created in smoke test'},
        format='json',
    )
    assert create_resp.status_code == 201
    ws_id = create_resp.json()['id']

    list_resp = api_client.get('/api/v1/workspaces/')
    assert list_resp.status_code == 200
    results = list_resp.json().get('results', list_resp.json())
    assert any(item['id'] == ws_id for item in results)

    patch_resp = api_client.patch(
        f'/api/v1/workspaces/{ws_id}/',
        {'name': 'Updated Smoke Workspace'},
        format='json',
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()['name'] == 'Updated Smoke Workspace'

    delete_resp = api_client.delete(f'/api/v1/workspaces/{ws_id}/')
    assert delete_resp.status_code == 204
    assert not Workspace.objects.filter(id=ws_id).exists()


@pytest.mark.django_db
def test_credential_crud_and_secret_masking_api(api_client):
    """Verify Credentials API encrypts secrets and never leaks raw secret values."""
    ws = Workspace.objects.create(name='Creds WS')
    raw_secret = 'sk-live-very-secret-token-987654'

    create_resp = api_client.post(
        '/api/v1/credentials/',
        {
            'workspace': str(ws.id),
            'name': 'OpenAI CI Key',
            'provider': 'OPENAI',
            'value': raw_secret,
        },
        format='json',
    )
    assert create_resp.status_code == 201
    payload = create_resp.json()
    assert raw_secret not in str(payload)
    assert '••••' in payload['masked_value']

    cred = Credential.objects.get(id=payload['id'])
    assert cred.get_secret() == raw_secret


@pytest.mark.django_db
def test_workflow_crud_and_validate_graph_api(api_client):
    """Verify Workflow creation and DAG graph validation endpoint."""
    ws = Workspace.objects.create(name='Workflows WS')
    nodes = [
        {'id': 'n1', 'type': 'trigger', 'position': {'x': 0, 'y': 0}, 'data': {'title': 'Start'}},
        {'id': 'n2', 'type': 'code', 'position': {'x': 200, 'y': 0}, 'data': {'title': 'Run', 'code': 'output = {"ok": True}'}},
    ]
    edges = [{'id': 'e1', 'source': 'n1', 'target': 'n2'}]

    create_resp = api_client.post(
        '/api/v1/workflows/',
        {
            'workspace': str(ws.id),
            'title': 'Smoke Flow',
            'nodes': nodes,
            'edges': edges,
        },
        format='json',
    )
    assert create_resp.status_code == 201
    wf_data = create_resp.json()
    assert wf_data['graph_diagnostics']['is_valid'] is True

    valid_resp = api_client.post(
        '/api/v1/workflows/validate-graph/',
        {'nodes': nodes, 'edges': edges},
        format='json',
    )
    assert valid_resp.status_code == 200
    assert valid_resp.json()['is_valid'] is True
    assert valid_resp.json()['has_cycle'] is False

    cyclic_edges = [
        {'id': 'e1', 'source': 'n1', 'target': 'n2'},
        {'id': 'e2', 'source': 'n2', 'target': 'n1'},
    ]
    cycle_resp = api_client.post(
        '/api/v1/workflows/validate-graph/',
        {'nodes': nodes, 'edges': cyclic_edges},
        format='json',
    )
    assert cycle_resp.status_code == 200
    assert cycle_resp.json()['is_valid'] is False
    assert cycle_resp.json()['has_cycle'] is True


@pytest.mark.django_db
def test_workflow_run_and_execution_logs_api(api_client):
    """Verify running a workflow via API creates execution records and node logs."""
    ws = Workspace.objects.create(name='Exec WS')
    wf = Workflow.objects.create(
        workspace=ws,
        title='API Run Smoke',
        nodes=[
            {'id': 't1', 'type': 'trigger', 'position': {'x': 0, 'y': 0}, 'data': {'title': 'Trigger'}},
            {'id': 'c1', 'type': 'code', 'position': {'x': 200, 'y': 0}, 'data': {'title': 'Compute', 'code': 'output = {"result": 42}'}},
        ],
        edges=[{'id': 'e1', 'source': 't1', 'target': 'c1'}],
    )

    def run_sync(target, args=()):
        class _SyncThread:
            daemon = False

            def start(self):
                target(*args)

        return _SyncThread()

    with patch('apps.workflows.views.threading.Thread', side_effect=run_sync):
        run_resp = api_client.post(
            f'/api/v1/workflows/{wf.id}/run/',
            {'payload': {'user': 'ci'}},
            format='json',
        )

    assert run_resp.status_code == 201
    exec_id = run_resp.json()['execution_id']

    detail_resp = api_client.get(f'/api/v1/executions/{exec_id}/')
    assert detail_resp.status_code == 200
    assert detail_resp.json()['status'] == 'COMPLETED'

    list_resp = api_client.get('/api/v1/executions/')
    assert list_resp.status_code == 200


@pytest.mark.django_db
def test_workflow_webhook_trigger_active_and_inactive(api_client):
    """Verify webhook endpoint accepts active workflows and rejects inactive ones."""
    ws = Workspace.objects.create(name='Webhook WS')
    wf = Workflow.objects.create(
        workspace=ws,
        title='Webhook Flow',
        is_active=True,
        nodes=[{'id': 't1', 'type': 'trigger', 'position': {'x': 0, 'y': 0}, 'data': {'title': 'Hook'}}],
        edges=[],
    )

    with patch('apps.workflows.views.threading.Thread') as mock_thread:
        mock_thread.return_value.start.return_value = None
        ok_resp = api_client.post(
            f'/api/v1/workflows/{wf.id}/webhook/',
            {'event': 'ping'},
            format='json',
        )
    assert ok_resp.status_code == 202
    assert ok_resp.json()['status'] == 'accepted'

    wf.is_active = False
    wf.save()
    rejected_resp = api_client.post(
        f'/api/v1/workflows/{wf.id}/webhook/',
        {'event': 'ping'},
        format='json',
    )
    assert rejected_resp.status_code == 400


@pytest.mark.django_db
def test_code_node_sandbox_blocks_unsafe_builtins():
    """Verify RestrictedPython sandbox prevents dangerous imports/builtins in Code nodes."""
    ws = Workspace.objects.create(name='Sandbox WS')
    wf = Workflow.objects.create(
        workspace=ws,
        title='Unsafe Code Flow',
        nodes=[
            {'id': 't1', 'type': 'trigger', 'position': {'x': 0, 'y': 0}, 'data': {'title': 'Start'}},
            {'id': 'c1', 'type': 'code', 'position': {'x': 200, 'y': 0}, 'data': {'title': 'Unsafe', 'code': 'import os\noutput = {"env": dict(os.environ)}'}},
        ],
        edges=[{'id': 'e1', 'source': 't1', 'target': 'c1'}],
    )
    execution = WorkflowExecution.objects.create(workflow=wf, trigger_type='MANUAL', trigger_payload={})
    WorkflowEngine(execution).run()

    execution.refresh_from_db()
    assert execution.status == 'FAILED'
