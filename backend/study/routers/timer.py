from contextlib import contextmanager

from fastapi import APIRouter, Request

from ..core.deps import MutateCtx, get_mutate_ctx, get_view_ctx
from ..schemas.timer import TimerAction, TimerStart
from ..services import timer as timer_service

view = contextmanager(get_view_ctx)
mutate = contextmanager(get_mutate_ctx)
router = APIRouter(prefix='/api/timer')


@router.get('')
def get_timer(request: Request):
    with view(request) as auth:
        timestamp = auth.ctx.now()
        state = timer_service.timer_row(auth.db, auth.user['id'])
        if not timer_service.needs_settlement(state, timestamp):
            return timer_service.timer_response(state, timestamp, auth.ctx.store.date(timestamp).isoformat())
    # Close the read snapshot first. Re-read and settle under BEGIN IMMEDIATE.
    with mutate(request) as auth:
        timestamp = auth.ctx.now()
        state = timer_service.current_state(auth.db, auth.user['id'], timestamp)
        return timer_service.timer_response(state, timestamp, auth.ctx.store.date(timestamp).isoformat())


@router.post('/start')
def start_timer(payload: TimerStart, auth: MutateCtx):
    timestamp = auth.ctx.now()
    today = auth.ctx.store.date(timestamp).isoformat()
    state = timer_service.start(auth.db, auth.user, payload, timestamp, today)
    return timer_service.timer_response(state, timestamp, today)


@router.post('/action')
def act_timer(payload: TimerAction, auth: MutateCtx):
    timestamp = auth.ctx.now()
    today = auth.ctx.store.date(timestamp).isoformat()
    result = timer_service.act(auth.db, auth.user['id'], payload, timestamp)
    return dict(result, now=timestamp, today=today)
