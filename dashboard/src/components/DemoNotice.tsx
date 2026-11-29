"use client";

import { usePathname } from "next/navigation";
import { DEMO_MODE } from "@/services/demo-data";

/**
 * In-content notice (distinct from the top DemoBanner) shown at the start of
 * each data/console page in demo mode, making explicit that the data on screen
 * is sample data and not real. Hidden on the marketing landing page ("/") and
 * for self-hosted installs.
 */
export default function DemoNotice() {
    const pathname = usePathname();

    if (!DEMO_MODE) return null;
    if (pathname === "/") return null; // landing page has no data to caveat

    return (
        <p className="dk-demo-note">
            <span className="dk-demo-tag">Sample data</span>
            These runs, costs and policies are made up to show how the console works.
        </p>
    );
}
