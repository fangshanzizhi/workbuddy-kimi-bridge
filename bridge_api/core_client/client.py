import asyncio
from typing import AsyncIterator

import grpc

import sys
sys.path.insert(0, "generated")

import bridge_pb2
import bridge_pb2_grpc


class BridgeCoreClient:
    def __init__(self, addr: str = "127.0.0.1:50051"):
        self.addr = addr
        self.channel = grpc.insecure_channel(addr)
        self.stub = bridge_pb2_grpc.BridgeCoreStub(self.channel)

    async def _call(self, fn, *args, **kwargs):
        return await asyncio.to_thread(fn, *args, **kwargs)

    async def spawn(
        self,
        session_id: str,
        prompt: str,
        cli_mode: str = "wire",
        cli_path: str = "kimi",
        cli_args: list[str] = None,
        cwd: str = "",
        timeout_sec: int = 600,
    ) -> bridge_pb2.SpawnResponse:
        if cli_args is None:
            cli_args = []
        req = bridge_pb2.SpawnRequest(
            session_id=session_id,
            prompt=prompt,
            cli_mode=cli_mode,
            cli_path=cli_path,
            cli_args=cli_args,
            cwd=cwd,
            timeout_sec=timeout_sec,
        )
        return await self._call(self.stub.Spawn, req)

    async def stop(self, session_id: str, force: bool = False) -> bridge_pb2.StopResponse:
        req = bridge_pb2.StopRequest(session_id=session_id, force=force)
        return await self._call(self.stub.StopProcess, req)

    async def status(self, session_id: str) -> bridge_pb2.ProcessStatus:
        req = bridge_pb2.StatusRequest(session_id=session_id)
        return await self._call(self.stub.GetProcessStatus, req)

    async def sample(self, pid: int) -> bridge_pb2.SampleResponse:
        req = bridge_pb2.SampleRequest(pid=pid)
        return await self._call(self.stub.SampleProcess, req)

    async def submit_approval(
        self,
        session_id: str,
        request_id: str,
        approved: bool,
        reason: str = "",
    ) -> bridge_pb2.ApprovalResponse:
        req = bridge_pb2.ApprovalSubmission(
            session_id=session_id,
            request_id=request_id,
            approved=approved,
            reason=reason,
        )
        return await self._call(self.stub.SubmitApproval, req)

    def send_prompt_stream(
        self,
        session_id: str,
        prompt: str,
    ) -> AsyncIterator[bridge_pb2.Event]:
        req = bridge_pb2.SendPromptRequest(session_id=session_id, prompt=prompt)
        return self.stub.SendPrompt(req)

    def subscribe_events(
        self,
        session_ids: list[str] = None,
    ) -> AsyncIterator[bridge_pb2.Event]:
        if session_ids is None:
            session_ids = []
        req = bridge_pb2.SubscribeRequest(session_ids=session_ids)
        return self.stub.SubscribeEvents(req)
