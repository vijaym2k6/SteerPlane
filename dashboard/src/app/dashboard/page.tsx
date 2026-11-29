"use client";

import { useCallback, useEffect, useState } from "react";
import { motion, AnimatePresence } from "framer-motion";

import { fetchRuns, RunListResponse } from "@/services/api";
import { ADMIN_TOKEN_EVENT } from "@/services/admin-auth";
import RunTable from "@/components/RunTable";

const stagger = {
    hidden: {},
    visible: { transition: { staggerChildren: 0.03, delayChildren: 0.05 } },
};

const fadeUp = {
    hidden: { opacity: 0, y: 8 },
    visible: {
        opacity: 1,
        y: 0,
        transition: { duration: 0.25, ease: [0.22, 1, 0.36, 1] as const },
    },
};

export default function DashboardPage() {
    const [data, setData] = useState<RunListResponse | null>(null);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState<string | null>(null);

    const loadRuns = useCallback(async () => {
        try {
            const result = await fetchRuns();
            setData(result);
            setError(null);
        } catch {
            setError("Cannot connect to SteerPlane API. Make sure the server is running on port 8000.");
        } finally {
            setLoading(false);
        }
    }, []);

    useEffect(() => {
        loadRuns();
        const interval = setInterval(loadRuns, 3000);
        window.addEventListener(ADMIN_TOKEN_EVENT, loadRuns);
        return () => {
            clearInterval(interval);
            window.removeEventListener(ADMIN_TOKEN_EVENT, loadRuns);
        };
    }, [loadRuns]);

    const runs = data?.runs || [];
    const totalRuns = data?.total || 0;
    const activeRuns = runs.filter((r) => r.status === "running").length;
    const totalCost = runs.reduce((sum, r) => sum + r.total_cost, 0);
    const totalSteps = runs.reduce((sum, r) => sum + r.total_steps, 0);

    const stats = [
        { label: "Runs", value: totalRuns, cls: "accent" },
        { label: "Running now", value: activeRuns, cls: "success" },
        { label: "Spend", value: `$${totalCost < 1 ? totalCost.toFixed(4) : totalCost.toFixed(2)}`, cls: "warning" },
        { label: "Steps", value: totalSteps.toLocaleString(), cls: "" },
    ];

    return (
        <>
            <motion.div
                className="page-header"
                initial={{ opacity: 0, y: 8 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ duration: 0.25, ease: [0.22, 1, 0.36, 1] as const }}
            >
                <h1 className="page-title">Runs</h1>
                <p className="page-subtitle">Every agent run, with what it cost and anything that was stopped.</p>
            </motion.div>

            <motion.div
                className="stats-row"
                variants={stagger}
                initial="hidden"
                animate="visible"
            >
                {stats.map((s) => (
                    <motion.div
                        key={s.label}
                        className="stat-card"
                        variants={fadeUp}
                    >
                        <div className="stat-label">{s.label}</div>
                        <div className={`stat-value ${s.cls}`}>{s.value}</div>
                    </motion.div>
                ))}
            </motion.div>

            <AnimatePresence mode="wait">
                {loading ? (
                    <motion.div
                        key="loading"
                        className="loading"
                        initial={{ opacity: 0 }}
                        animate={{ opacity: 1 }}
                        exit={{ opacity: 0, transition: { duration: 0.2 } }}
                    >
                        <div className="loading-spinner" />
                        Loading runs...
                    </motion.div>
                ) : error ? (
                    <motion.div
                        key="error"
                        className="error-card"
                        initial={{ opacity: 0, y: 10 }}
                        animate={{ opacity: 1, y: 0 }}
                        exit={{ opacity: 0 }}
                    >
                        <h4>Canât reach the API</h4>
                        <p>{error}</p>
                    </motion.div>
                ) : (
                    <motion.div
                        key="table"
                        initial={{ opacity: 0, y: 8 }}
                        animate={{ opacity: 1, y: 0 }}
                        transition={{ delay: 0.05, duration: 0.25, ease: [0.22, 1, 0.36, 1] as const }}
                    >
                        <RunTable runs={runs} />
                    </motion.div>
                )}
            </AnimatePresence>
        </>
    );
}
