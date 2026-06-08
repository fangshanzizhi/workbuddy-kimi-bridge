'use client';

import { useEffect, useState } from 'react';
import { TaskList } from '@/components/TaskList';
import { ApprovalCard } from '@/components/ApprovalCard';

interface Task {
  session_id: string;
  status: string;
  prompt_preview: string;
  elapsed_sec: number;
}

interface PendingApproval {
  session_id: string;
  request_id: string;
  command: string;
  description: string;
}

export default function Home() {
  const [tasks, setTasks] = useState<Task[]>([]);
  const [approvals, setApprovals] = useState<PendingApproval[]>([]);
  const [wsStatus, setWsStatus] = useState<'connecting' | 'open' | 'closed'>('connecting');

  useEffect(() => {
    fetchTasks();

    const ws = new WebSocket('ws://127.0.0.1:3001/ws');

    ws.onopen = () => {
      setWsStatus('open');
      ws.send(JSON.stringify({ action: 'subscribe', session_id: '__all__' }));
    };

    ws.onclose = () => setWsStatus('closed');

    ws.onmessage = (e) => {
      const event = JSON.parse(e.data);
      if (event.type === 'taskUpdate' || event.type === 'approvalRequest' || event.type === 'processExit') {
        fetchTasks();
      }
      if (event.type === 'approvalRequest') {
        setApprovals((prev) => [
          ...prev,
          {
            session_id: event.session_id,
            request_id: event.request_id,
            command: event.command,
            description: event.description,
          },
        ]);
      }
    };

    const interval = setInterval(fetchTasks, 3000);

    return () => {
      ws.close();
      clearInterval(interval);
    };
  }, []);

  async function fetchTasks() {
    try {
      const res = await fetch('http://127.0.0.1:8742/tasks');
      const data = await res.json();
      setTasks(data.tasks || []);
    } catch (e) {
      console.error('fetch tasks failed', e);
    }
  }

  async function handleApprove(sessionId: string, requestId: string, approved: boolean) {
    try {
      await fetch(`http://127.0.0.1:8742/task/${sessionId}/approve`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ approved, reason: 'dashboard' }),
      });
      setApprovals((prev) => prev.filter((a) => a.request_id !== requestId));
    } catch (e) {
      console.error('approve failed', e);
    }
  }

  return (
    <main className="min-h-screen p-6">
      <header className="mb-6 flex items-center justify-between">
        <h1 className="text-2xl font-bold">kimi-bridge Dashboard</h1>
        <div className="flex items-center gap-2">
          <span>WebSocket:</span>
          <span
            className={`inline-block h-3 w-3 rounded-full ${
              wsStatus === 'open' ? 'bg-green-500' : wsStatus === 'connecting' ? 'bg-yellow-500' : 'bg-red-500'
            }`}
          />
        </div>
      </header>

      {approvals.length > 0 && (
        <section className="mb-6 space-y-3">
          <h2 className="text-lg font-semibold">待审批请求</h2>
          {approvals.map((a) => (
            <ApprovalCard
              key={a.request_id}
              sessionId={a.session_id}
              requestId={a.request_id}
              command={a.command}
              description={a.description}
              onDecide={(approved) => handleApprove(a.session_id, a.request_id, approved)}
            />
          ))}
        </section>
      )}

      <section>
        <h2 className="mb-3 text-lg font-semibold">任务列表</h2>
        <TaskList tasks={tasks} />
      </section>
    </main>
  );
}
