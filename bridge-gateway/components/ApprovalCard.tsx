interface ApprovalCardProps {
  sessionId: string;
  requestId: string;
  command: string;
  description: string;
  onDecide: (approved: boolean) => void;
}

export function ApprovalCard({ sessionId, command, description, onDecide }: ApprovalCardProps) {
  return (
    <div className="rounded-lg border border-yellow-200 bg-yellow-50 p-4">
      <h3 className="font-semibold text-yellow-900">⚠️ 工具调用审批请求</h3>
      <p className="mt-1 text-sm text-gray-600">会话: {sessionId}</p>
      <code className="mt-2 block rounded bg-gray-100 p-2 text-sm">{command}</code>
      <p className="mt-2 text-sm">{description}</p>
      <div className="mt-3 flex gap-2">
        <button
          className="rounded bg-green-600 px-4 py-2 text-sm text-white hover:bg-green-700"
          onClick={() => onDecide(true)}
        >
          批准
        </button>
        <button
          className="rounded bg-red-600 px-4 py-2 text-sm text-white hover:bg-red-700"
          onClick={() => onDecide(false)}
        >
          拒绝
        </button>
      </div>
    </div>
  );
}
