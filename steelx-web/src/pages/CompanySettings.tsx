import { Link } from "react-router-dom";

import { Page } from "../admin/kit";
import { Appearance } from "../components/Appearance";
import { Brand } from "../components/ui";

/** Settings for company users (stockists, buyers, NBFC). Appearance is personal to the signed-in person. */
export default function CompanySettings() {
  return (
    <>
      <header className="top"><Brand /><span className="grow" /><Link className="btn btn-quiet" to="/home">Back to workspace</Link></header>
      <Page title="Settings">
        <div className="card" style={{ padding: 18, maxWidth: 880 }}>
          <h3 style={{ marginTop: 0 }}>Appearance</h3>
          <Appearance />
        </div>
      </Page>
    </>
  );
}
