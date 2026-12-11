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
from apps.executions.models import WorkflowExecution
from apps.workflows.models import Workflow
from apps.workspaces.models import Workspace

pytestmark = pytest.mark.integration


@pytest.mark.django_db
def test_pg_end_to_end_workspace_credential_workflow_execution():
    """End-to-end integration test: Workspace -> Credential -> Workflow -> Execution -> Logs API."""
    client = APIClient()

    ws_resp = client.post(
        '/api/v1/workspaces/',
        {'name': 'PG Integration WS', 'description': 'PostgreSQL 16 integration check'},
        format='json',
    )
    assert ws_resp.status_code == 201
    ws_id = ws_resp.json()['id']

    cred_resp = client.post(
        '/api/v1/credentials/',
        {
            'workspace': ws_id,
            'name': 'PG Secret',
            'provider': 'OPENAI',
            'value': 'sk-pg-integration-secret-1234',
        },
        format='json',
    )
    assert cred_resp.status_code == 201
    assert Credential.objects.get(id=cred_resp.json()['id']).get_secret() == 'sk-pg-integration-secret-1234'

    wf_resp = client.post(
        '/api/v1/workflows/',
        {
            'workspace': ws_id,
            'title': 'PG E2E Flow',
            'nodes': [
                {'id': 't1', 'type': 'trigger', 'position': {'x': 0, 'y': 0}, 'data': {'title': 'Start'}},
                {
                    'id': 'cond1',
                    'type': 'condition',
                    'position': {'x': 200, 'y': 0},
                    'data': {'title': 'Gate', 'expression': 'amount >= 100'},
                },
                {
                    'id': 'c_ok',
                    'type': 'code',
                    'position': {'x': 400, 'y': 0},
                    'data': {'title': 'Approve', 'code': 'output = {"approved": True}'},
                },
            ],
            'edges': [
                {'id': 'e1', 'source': 't1', 'target': 'cond1'},
                {'id': 'e2', 'source': 'cond1', 'target': 'c_ok', 'sourceHandle': 'true'},
            ],
        },
        format='json',
    )
    assert wf_resp.status_code == 201
    wf_id = wf_resp.json()['id']

    def run_sync(target, args=()):
        class _SyncThread:
            daemon = False

            def start(self):
                target(*args)

        return _SyncThread()

    with patch('apps.workflows.views.threading.Thread', side_effect=run_sync):
        run_resp = client.post(
            f'/api/v1/workflows/{wf_id}/run/',
            {'payload': {'amount': 250}},
            format='json',
        )

    assert run_resp.status_code == 201
    exec_id = run_resp.json()['execution_id']

    exec_detail = client.get(f'/api/v1/executions/{exec_id}/')
    assert exec_detail.status_code == 200
    assert exec_detail.json()['status'] == 'COMPLETED'
    assert WorkflowExecution.objects.get(id=exec_id).logs.count() == 3
    assert Workflow.objects.filter(id=wf_id).exists()
    assert Workspace.objects.filter(id=ws_id).exists()
