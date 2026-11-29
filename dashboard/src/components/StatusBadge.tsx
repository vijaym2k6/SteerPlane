"use client";

interface StatusBadgeProps {
    status: string;
}

const statusConfig: Record<string, { label: string; className: string }> = {
    running: { label: "Running", className: "status-running" },
    awaiting_approval: { label: "Waiting for approval", className: "status-awaiting-approval" },
    completed: { label: "Completed", className: "status-completed" },
    failed: { label: "Failed", className: "status-failed" },
    terminated: { label: "Stopped", className: "status-terminated" },
};

export default function StatusBadge({ status }: StatusBadgeProps) {
    const config = statusConfig[status] || { label: status.replace(/_/g, " "), className: "status-unknown" };

    return (
        <span className={`status-badge ${config.className}`}>
            <span className="status-icon" aria-hidden="true" />
            {config.label}
        </span>
    );
}
