/**
 * Privacy policy and terms of use.
 *
 * Written from what Flow's code actually does: what the backend stores, which
 * outside services receive data, and which account controls exist. Update it
 * when those change. The operator's name and contact address come from
 * VITE_LEGAL_OPERATOR_NAME and VITE_LEGAL_CONTACT_EMAIL so they are never
 * guessed here.
 */
export type LegalDoc = "privacy" | "terms";
export type LegalLang = "en" | "ar";

export interface LegalSection { heading: string; body: string[] }
export interface LegalText { title: string; intro: string; sections: LegalSection[] }

export const LEGAL_UPDATED = "2026-12-16";

const en: Record<LegalDoc, LegalText> = {
  privacy: {
    title: "Privacy policy",
    intro: "This policy explains what Flow collects, why, who processes it on our behalf, and how you can control it.",
    sections: [
      {
        heading: "What we collect",
        body: [
          "Account details: your email address and name, and either a hashed password or the identity returned by Google, GitHub or Microsoft when you sign in with them.",
          "Content you create: projects and their files, conversations with the assistant, automations, customer and lead records you add, designs, lessons and anything else you save in Flow.",
          "Connected accounts you authorise, such as Gmail for the career assistant or social platforms for publishing. Their access tokens are stored encrypted and used only for the actions you request.",
          "Billing status: plan, subscription and payment status. Card details are handled by our payment providers; Flow never receives or stores card numbers.",
          "Technical data: IP address, browser information and request logs, used for security, abuse prevention and rate limiting.",
          "Campaign tags (utm parameters) from the link that brought you to Flow, kept in your browser session and recorded when you sign up.",
        ],
      },
      {
        heading: "How we use it",
        body: [
          "To provide the features you use, keep your account secure, process payments, send account emails (verification, password reset, notifications you enable) and answer support requests.",
          "We do not sell personal data and do not use your content to train AI models.",
        ],
      },
      {
        heading: "AI processing",
        body: [
          "When you use an AI feature, the text, files and context needed for that request are sent to the AI provider that serves it (such as Anthropic, OpenAI or Google) to generate the response. Review AI output before relying on it.",
        ],
      },
      {
        heading: "Service providers",
        body: [
          "Flow relies on processors that handle data on our behalf: hosting and database (Render), web hosting (Vercel), payments (Stripe, and Payhip for the study library), AI providers, email delivery, and the sign-in and platform providers you choose to connect.",
        ],
      },
      {
        heading: "Retention and deletion",
        body: [
          "Your data is kept while your account exists. You can delete your account from Settings; this removes your account and the data linked to it, except records we must keep for billing, security or legal obligations.",
          "You can ask us to access, correct, export or delete your personal data using the contact below.",
        ],
      },
      {
        heading: "Security",
        body: [
          "Connections are encrypted in transit, passwords are stored only as hashes, and connected-account tokens are encrypted at rest. Access to each organization's data is limited to its members.",
        ],
      },
    ],
  },
  terms: {
    title: "Terms of use",
    intro: "By creating an account or using Flow you agree to these terms.",
    sections: [
      {
        heading: "Your account",
        body: [
          "Keep your sign-in details secure and tell us about any unauthorised use. You are responsible for activity in your account and your organization.",
        ],
      },
      {
        heading: "Acceptable use",
        body: [
          "Do not use Flow to break the law, infringe others' rights, send spam, distribute malware, attack or probe other systems, or bypass usage limits and security controls.",
          "You are responsible for the apps, automations and messages you build or send with Flow, and for having permission to contact the people in your customer and lead records.",
        ],
      },
      {
        heading: "AI output",
        body: [
          "AI-generated text, code and designs can be wrong or incomplete. Check them before you publish, deploy or rely on them.",
        ],
      },
      {
        heading: "Plans and payment",
        body: [
          "Paid plans are billed in advance through our payment provider at the price shown when you subscribe. You can cancel at any time; access continues until the end of the paid period. Taxes may apply.",
        ],
      },
      {
        heading: "Your content",
        body: [
          "You keep ownership of the content you create. You give Flow permission to store, process and display it only as needed to run the service for you.",
        ],
      },
      {
        heading: "Availability and liability",
        body: [
          "We work to keep Flow available and secure, but the service is provided as is, without a guarantee of uninterrupted operation. To the extent the law allows, Flow is not liable for indirect losses or lost profits.",
        ],
      },
      {
        heading: "Suspension and changes",
        body: [
          "We may suspend accounts that break these terms. We may update these terms; the date above shows the latest version, and continuing to use Flow after an update means you accept it.",
        ],
      },
    ],
  },
};

const ar: Record<LegalDoc, LegalText> = {
  privacy: {
    title: "سياسة الخصوصية",
    intro: "توضح هذه السياسة ما يجمعه Flow ولماذا، ومن يعالجه نيابة عنا، وكيف تتحكم فيه.",
    sections: [
      {
        heading: "ما الذي نجمعه",
        body: [
          "بيانات الحساب: بريدك الإلكتروني واسمك، وإما كلمة مرور مُجزّأة (hash) أو الهوية التي تعيدها Google أو GitHub أو Microsoft عند الدخول بها.",
          "المحتوى الذي تنشئه: المشاريع وملفاتها، ومحادثاتك مع المساعد، والأتمتة، وسجلات العملاء والعملاء المحتملين التي تضيفها، والتصاميم والدروس وكل ما تحفظه في Flow.",
          "الحسابات المتصلة التي تأذن بها، مثل Gmail لمساعد الوظائف أو منصات التواصل للنشر. تُحفظ رموز الوصول مشفّرة وتُستخدم فقط للإجراءات التي تطلبها.",
          "حالة الفوترة: الخطة والاشتراك وحالة الدفع. تتولى جهات الدفع بيانات البطاقة؛ لا يستلم Flow أرقام البطاقات ولا يحفظها.",
          "البيانات التقنية: عنوان IP ومعلومات المتصفح وسجلات الطلبات، وتُستخدم للأمان ومنع إساءة الاستخدام وتحديد معدل الطلبات.",
          "وسوم الحملات (utm) من الرابط الذي أوصلك إلى Flow، تُحفظ في جلسة متصفحك وتُسجَّل عند التسجيل.",
        ],
      },
      {
        heading: "كيف نستخدمها",
        body: [
          "لتقديم الميزات التي تستخدمها، وحماية حسابك، ومعالجة المدفوعات، وإرسال رسائل الحساب (التحقق، استعادة كلمة المرور، الإشعارات التي تفعّلها)، والرد على طلبات الدعم.",
          "لا نبيع البيانات الشخصية، ولا نستخدم محتواك لتدريب نماذج الذكاء الاصطناعي.",
        ],
      },
      {
        heading: "المعالجة بالذكاء الاصطناعي",
        body: [
          "عند استخدام ميزة ذكاء اصطناعي، يُرسَل النص والملفات والسياق اللازم لذلك الطلب إلى مزوّد الذكاء الاصطناعي الذي يخدمه (مثل Anthropic أو OpenAI أو Google) لتوليد الرد. راجع المخرجات قبل الاعتماد عليها.",
        ],
      },
      {
        heading: "مزوّدو الخدمة",
        body: [
          "يعتمد Flow على جهات تعالج البيانات نيابة عنا: الاستضافة وقاعدة البيانات (Render)، واستضافة الواجهة (Vercel)، والمدفوعات (Stripe، وPayhip لمكتبة الملخصات)، ومزوّدو الذكاء الاصطناعي، وخدمة إرسال البريد، ومزوّدو الدخول والمنصات التي تختار ربطها.",
        ],
      },
      {
        heading: "الاحتفاظ والحذف",
        body: [
          "نحتفظ ببياناتك ما دام حسابك قائمًا. يمكنك حذف حسابك من الإعدادات؛ فيُزال الحساب والبيانات المرتبطة به، باستثناء السجلات التي يلزمنا الاحتفاظ بها للفوترة أو الأمان أو لالتزامات قانونية.",
          "يمكنك طلب الاطلاع على بياناتك الشخصية أو تصحيحها أو تصديرها أو حذفها عبر وسيلة التواصل أدناه.",
        ],
      },
      {
        heading: "الأمان",
        body: [
          "الاتصالات مشفّرة أثناء النقل، وكلمات المرور محفوظة كقيم مُجزّأة فقط، ورموز الحسابات المتصلة مشفّرة عند التخزين. الوصول إلى بيانات كل مؤسسة مقصور على أعضائها.",
        ],
      },
    ],
  },
  terms: {
    title: "شروط الاستخدام",
    intro: "بإنشاء حساب أو استخدام Flow فإنك توافق على هذه الشروط.",
    sections: [
      {
        heading: "حسابك",
        body: [
          "حافظ على سرية بيانات الدخول وأبلغنا عن أي استخدام غير مصرّح به. أنت مسؤول عن النشاط في حسابك ومؤسستك.",
        ],
      },
      {
        heading: "الاستخدام المقبول",
        body: [
          "لا تستخدم Flow لمخالفة القانون، أو انتهاك حقوق الآخرين، أو إرسال رسائل مزعجة، أو نشر برمجيات خبيثة، أو مهاجمة أنظمة أخرى أو فحصها، أو تجاوز حدود الاستخدام وضوابط الأمان.",
          "أنت مسؤول عن التطبيقات والأتمتة والرسائل التي تبنيها أو ترسلها عبر Flow، وعن حصولك على إذن التواصل مع الأشخاص في سجلات عملائك.",
        ],
      },
      {
        heading: "مخرجات الذكاء الاصطناعي",
        body: [
          "قد تكون النصوص والشيفرة والتصاميم المولّدة بالذكاء الاصطناعي خاطئة أو ناقصة. راجعها قبل نشرها أو تشغيلها أو الاعتماد عليها.",
        ],
      },
      {
        heading: "الخطط والدفع",
        body: [
          "تُدفع الخطط المدفوعة مقدمًا عبر جهة الدفع وبالسعر المعروض عند الاشتراك. يمكنك الإلغاء في أي وقت، ويستمر الوصول حتى نهاية الفترة المدفوعة. قد تُطبَّق ضرائب.",
        ],
      },
      {
        heading: "محتواك",
        body: [
          "يبقى المحتوى الذي تنشئه ملكًا لك. وتمنح Flow إذنًا بتخزينه ومعالجته وعرضه بالقدر اللازم فقط لتشغيل الخدمة لك.",
        ],
      },
      {
        heading: "التوفر والمسؤولية",
        body: [
          "نعمل على إبقاء Flow متاحًا وآمنًا، لكن الخدمة تُقدَّم كما هي دون ضمان لعملها دون انقطاع. وفي الحدود التي يسمح بها القانون، لا يتحمل Flow مسؤولية الخسائر غير المباشرة أو الأرباح الفائتة.",
        ],
      },
      {
        heading: "الإيقاف والتعديلات",
        body: [
          "يجوز لنا إيقاف الحسابات التي تخالف هذه الشروط. وقد نحدّث هذه الشروط؛ ويوضح التاريخ أعلاه آخر نسخة، واستمرارك في استخدام Flow بعد التحديث يعني قبولك له.",
        ],
      },
    ],
  },
};

export function legalText(doc: LegalDoc, lang: string): LegalText {
  return (lang.startsWith("ar") ? ar : en)[doc];
}

export function legalDocForPath(pathname: string): LegalDoc | null {
  const path = pathname.replace(/\/+$/, "");
  if (path === "/privacy") return "privacy";
  if (path === "/terms") return "terms";
  return null;
}
