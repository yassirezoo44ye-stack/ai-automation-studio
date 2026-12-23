import { useTranslation } from "react-i18next";
import { LEGAL_UPDATED, legalText, type LegalDoc } from "./legalContent";
import "./legal.css";

const OPERATOR = (import.meta.env.VITE_LEGAL_OPERATOR_NAME ?? "").trim();
const CONTACT = (import.meta.env.VITE_LEGAL_CONTACT_EMAIL ?? "").trim();

/** Public privacy policy / terms page, reachable signed in or out. */
export function LegalPage({ doc }: { doc: LegalDoc }) {
  const { i18n } = useTranslation();
  const ar = (i18n?.language ?? "en").startsWith("ar");
  const text = legalText(doc, ar ? "ar" : "en");
  const other: LegalDoc = doc === "privacy" ? "terms" : "privacy";
  const otherTitle = legalText(other, ar ? "ar" : "en").title;

  return (
    <main className="legal-page" dir={ar ? "rtl" : "ltr"} lang={ar ? "ar" : "en"}>
      <article className="legal-page__body">
        <a className="legal-page__back" href="/">{ar ? "→ العودة إلى Flow" : "← Back to Flow"}</a>
        <h1>{text.title}</h1>
        <p className="legal-page__updated">
          {ar ? "آخر تحديث: " : "Last updated: "}<time dateTime={LEGAL_UPDATED}>{LEGAL_UPDATED}</time>
        </p>
        <p>{text.intro}</p>
        {text.sections.map(section => (
          <section key={section.heading}>
            <h2>{section.heading}</h2>
            {section.body.map(paragraph => <p key={paragraph}>{paragraph}</p>)}
          </section>
        ))}
        <section>
          <h2>{ar ? "التواصل" : "Contact"}</h2>
          <p>
            {OPERATOR && <>{ar ? "تُشغّل الخدمة بواسطة " : "Flow is operated by "}{OPERATOR}. </>}
            {CONTACT
              ? <>{ar ? "للأسئلة أو طلبات البيانات راسلنا على " : "For questions or data requests, email "}<a href={`mailto:${CONTACT}`}>{CONTACT}</a>.</>
              : (ar ? "للأسئلة أو طلبات البيانات استخدم الدعم من داخل حسابك." : "For questions or data requests, use support from inside your account.")}
          </p>
        </section>
        <p className="legal-page__other"><a href={`/${other}`}>{otherTitle}</a></p>
      </article>
    </main>
  );
}
