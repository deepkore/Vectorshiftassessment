# slack.py
import datetime
import json
import secrets
from fastapi import Request, HTTPException
from fastapi.responses import HTMLResponse
import httpx
import asyncio
import base64
import hashlib

import requests
from integrations.integration_item import IntegrationItem

from redis_client import add_key_value_redis, get_value_redis, delete_key_redis

# CLIENT_ID = 'XXX'
# CLIENT_SECRET = 'XXX'
CLIENT_ID = '59a23ca6-a468-4079-b15c-eb99df3ede1c'
CLIENT_SECRET = '90b8b422-fc4d-4fc8-b2e1-664bea76c9fc'
REDIRECT_URI = 'http://localhost:8000/integrations/hubspot/oauth2callback'
SCOPES = 'crm.objects.contacts.write%20crm.schemas.deals.read%20oauth%20crm.objects.companies.write%20crm.objects.companies.read%20crm.objects.deals.write%20crm.objects.contacts.read'
authorization_url = f'https://app.hubspot.com/oauth/authorize?client_id={CLIENT_ID}&redirect_uri={REDIRECT_URI}'



async def authorize_hubspot(user_id, org_id):
    state_data = {
        'state': secrets.token_urlsafe(32),
        'user_id': user_id,
        'org_id': org_id
    } 
    encoded_state = json.dumps(state_data)
    await  add_key_value_redis(f'hubspot_state:{org_id}:{user_id}', json.dumps(state_data), expire=600)
    auth_url= f'{authorization_url}&scope={SCOPES}&state={encoded_state}'
    return auth_url

async def oauth2callback_hubspot(request: Request):
    if request.query_params.get('error'):
        raise HTTPException(status_code=400, detail=request.query_params.get('error'))
    code = request.query_params.get('code')
    encoded_state = request.query_params.get('state')
    state_data = json.loads(encoded_state)
    original_state = state_data.get('state')
    user_id = state_data.get('user_id')
    org_id = state_data.get('org_id')

    saved_state = await get_value_redis(f'hubspot_state:{org_id}:{user_id}')


    if not saved_state or original_state != json.loads(saved_state).get('state'):
        raise HTTPException(status_code=400, detail='State does not match.')

    async with httpx.AsyncClient() as client:
        response, _ = await asyncio.gather(
            client.post(
                'https://api.hubapi.com/oauth/v1/token',
                data={
                    'grant_type': 'authorization_code',
                    'client_id':CLIENT_ID,
                    'client_secret':CLIENT_SECRET,
                    'redirect_uri': REDIRECT_URI,
                    'code': code,
                },
                headers={'Content-Type': 'application/x-www-form-urlencoded'}
            ),
            delete_key_redis(f'hubspot_state:{org_id}:{user_id}'),
        )

    await add_key_value_redis(f'hubspot_credentials:{org_id}:{user_id}', json.dumps(response.json()), expire=600)
    
    close_window_script = """
    <html>
        <script>
            window.close();
        </script>
    </html>
    """
    return HTMLResponse(content=close_window_script)
    

async def get_hubspot_credentials(user_id, org_id):
    credentials = await get_value_redis(f'hubspot_credentials:{org_id}:{user_id}')
    if not credentials:
        raise HTTPException(status_code=400, detail='No credentials found.')
    credentials = json.loads(credentials)
    if not credentials:
        raise HTTPException(status_code=400, detail='No credentials found.')
    await delete_key_redis(f'hubspot_credentials:{org_id}:{user_id}')
    return credentials

def create_integration_item_metadata_object(
        response_json: str, item_type: str, parent_id=None, parent_name=None
) -> IntegrationItem:
    parent_id = None if parent_id is None else parent_id + '_Base'
    integration_item_metadata = IntegrationItem(
        id=response_json.get('id', None) + '_' + item_type,
        name=response_json.get('name', None),
        type=item_type,
        parent_id=parent_id,
        parent_path_or_name=parent_name,
    )

    return integration_item_metadata

async def get_items_hubspot(credentials):
    """
    Fetch items from HubSpot and return a list of IntegrationItem objects.
    """
    credentials = json.loads(credentials)
    access_token = credentials.get("access_token")
    headers = {"Authorization": f"Bearer {access_token}"}
    
    # List to store all integration items
    list_of_integration_items = []
    
    # Define endpoints to fetch data
    endpoints = {
        "contacts","companies","deals",
    }
    # Fetch data from each endpoint
    for endpoint in endpoints:
        has_more = True
        after = None  # For pagination
        while has_more:
            params = {"limit": 100}
            if after:
                params["after"] = after
            url =f'https://api.hubapi.com/crm/v3/objects/{endpoint}'
            response = requests.get(url, headers=headers, params=params)
            if response.status_code == 200:
                data = response.json()
                items = data.get("results", [])
                for item in items:
                    list_of_integration_items.append(
                        IntegrationItem(
                            id=item.get("id"),
                            name=item.get("properties", {}).get("hs_object_id", item.get("id")),
                            type=endpoint,
                            url=url, 
                        )
                    )
                # Check for pagination
                after = data.get("paging", {}).get("next", {}).get("after")
                has_more = after is not None
            else:
                print(f"Failed to fetch {endpoint}: {response.status_code}, {response.text}")
                break

    print(f"List of HubSpot Integration Items: {list_of_integration_items}")
    return list_of_integration_items


