import WithdrawalsPanel from "../../components/WithdrawalsPanel";
import { PageHeader } from "../../components/ui";
import { useAuth } from "../../lib/auth";

export default function FundsPage() {
  const { can } = useAuth();
  return <div className="space-y-5"><PageHeader title="My business funds" subtitle="Money your pharmacy has received online, kept apart from the platform's subscription revenue." /><WithdrawalsPanel path="/withdrawals/" canWithdraw={can("accounting.manage")} /></div>;
}
