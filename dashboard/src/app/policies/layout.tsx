import type { Metadata } from 'next';

export const metadata: Metadata = {
  title: 'Policies',
  description:
    'Write the rules that block dangerous AI agent tool calls, rate-limit repeated actions and require a person's approval, and see them checked before each action runs.',
};

export default function Layout({ children }: { children: React.ReactNode }) {
  return children;
}
