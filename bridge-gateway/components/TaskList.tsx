interface Task {
  session_id: string;
  status: string;
  prompt_preview: string;
  elapsed_sec: number;
}

interface TaskListProps {
  tasks: Task[];
}

export function TaskList({ tasks }: TaskListProps) {
  if (tasks.length === 0) {
    return <p className="text-gray-500">暂无任务</p>;
  }

  return (
    <div className="overflow-hidden rounded-lg border bg-white shadow">
      <table className="min-w-full text-left text-sm">
        <thead className="bg-gray-100">
          <tr>
            <th className="px-4 py-2 font-semibold">会话 ID</th>
            <th className="px-4 py-2 font-semibold">状态</th>
            <th className="px-4 py-2 font-semibold">Prompt 预览</th>
            <th className="px-4 py-2 font-semibold">耗时(s)</th>
          </tr>
        </thead>
        <tbody>
          {tasks.map((t) => (
            <tr key={t.session_id} className="border-t hover:bg-gray-50">
              <td className="px-4 py-2 font-mono">{t.session_id}</td>
              <td className="px-4 py-2">
                <StatusBadge status={t.status} />
              </td>
              <td className="px-4 py-2">{t.prompt_preview}</td>
              <td className="px-4 py-2">{t.elapsed_sec.toFixed(1)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function StatusBadge({ status }: { status: string }) {
  const colorMap: Record<string, string> = {
    started: 'bg-blue-100 text-blue-800',
    running: 'bg-green-100 text-green-800',
    awaiting_approval: 'bg-yellow-100 text-yellow-800',
    finished: 'bg-gray-100 text-gray-800',
    error: 'bg-red-100 text-red-800',
    stopped: 'bg-gray-100 text-gray-600',
  };
  return (
    <span className={`rounded px-2 py-0.5 text-xs font-medium ${colorMap[status] || 'bg-gray-100'}`}>
      {status}
    </span>
  );
}
