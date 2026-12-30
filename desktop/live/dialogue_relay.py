"""Host turn identity and trusted handoff imports for the native controller."""
from contextlib import closing
import sys

import bridge
from oversight import require
import workspaces as ws

# Installed runtime has the handoff helpers beside this module. Development uses
# the Skill sources directly. Never import anything from the user's project.
if not (ws.ROOT / 'CONTINUUM-MANIFEST.json').is_file():
    sys.path.insert(0, str(ws.directory(ws.ROOT / 'skills/continuum/scripts')))
import handoff


def current_turn(session):
    """Get only the current turn id. Never load messages or subscribe a second writer."""
    with closing(bridge.Channel(session.server.creation_exe, session.root)) as client:
        bridge.initialize(client)
        page = client.rpc('thread/turns/list', threadId=session.owner, itemsView='notLoaded',
                          sortDirection='desc', limit=1)
    row, = page['data']
    require(row.get('itemsView') == 'notLoaded' and row.get('items') == []
            and row.get('status') == 'inProgress', '无法确认当前主对话的活动回合，未采样。')
    return handoff.thread_id(row['id'])
