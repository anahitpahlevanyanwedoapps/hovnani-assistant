import type { AnswerStatus, Citation, Referral } from '../types';

/**
 * Canned answers so the UI can be built before the RAG pipeline exists.
 * Book titles are placeholders — the real ones come from the licensed library.
 */

interface MockReply {
  content: string;
  citations: Omit<Citation, 'id'>[];
  referral: Referral | null;
  status: AnswerStatus;
}

const MEDICAL = /(ջերմ|տենդ|ցնցում|արյուն|թունավոր|շնչ|դեղ|fever|seizure|bleed|poison|breath|medicine|dose|rash|ցան)/i;
const FAITH = /(աղոթ|եկեղեց|մկրտ|Աստված|հավատ|pray|church|baptis|god|faith)/i;

const parentingSources: Omit<Citation, 'id'>[] = [
  { sourceTitle: 'Երեխայի զարգացման հիմունքներ', author: 'Placeholder A.', page: 42, collection: 'parenting' },
  { sourceTitle: 'Հանգիստ ծնողներ, երջանիկ երեխաներ', author: 'Placeholder B.', page: 117, collection: 'parenting' },
  { sourceTitle: 'Վաղ մանկության դաստիարակություն', author: 'Placeholder C.', page: 9, collection: 'parenting' },
];

const faithSource: Omit<Citation, 'id'> = {
  sourceTitle: 'Աղոթքներ ընտանիքի համար',
  page: null,
  collection: 'faith',
  url: 'https://hovnani.am',
};

const text = {
  hy: {
    answer:
      'Սա փորձնական պատասխան է՝ ինտերֆեյսը ստուգելու համար։ Իրական պատասխանը կկազմվի միայն ընտրված գրքերից։\n\n' +
      'Ընդհանուր առմամբ, աղբյուրները խորհուրդ են տալիս՝\n' +
      '• պահպանել հանգիստ և կայուն առօրյա,\n' +
      '• անվանել երեխայի զգացմունքները («Տեսնում եմ, որ բարկացած ես»),\n' +
      '• սահմանել պարզ և հետևողական սահմաններ։',
    medical:
      'Այս հարցը կարող է կապված լինել երեխայի առողջության հետ։ Ես չեմ կարող ախտորոշել կամ դեղաչափ առաջարկել։ ' +
      'Խնդրում ենք դիմել մանկաբույժին, իսկ շտապ դեպքում՝ զանգահարել 911։',
    faith:
      'Սա փորձնական պատասխան է հավատքի թեմայով։ Իրական պատասխանը կհիմնվի Հովնանիի նյութերի վրա, իսկ մանրամասն հարցերի համար կարող եք դիմել քահանայի։',
    refusal: 'Այս թեմայով տեղեկություն չգտա իմ աղբյուրներում։ Փորձեք ձևակերպել այլ կերպ։',
  },
  en: {
    answer:
      'This is a demo answer to test the interface. Real answers will come only from the selected books.\n\n' +
      'In general, the sources recommend:\n' +
      '• keeping a calm and predictable routine,\n' +
      '• naming your child\'s feelings ("I can see you\'re angry"),\n' +
      '• setting clear and consistent limits.',
    medical:
      "This question may relate to your child's health. I can't diagnose or suggest doses. " +
      'Please contact a pediatrician, and in an emergency call 911.',
    faith:
      'This is a demo answer on a faith topic. Real answers will draw on Hovnani content; for detailed questions you can ask a priest.',
    refusal: "I couldn't find information on this topic in my sources. Try rephrasing your question.",
  },
};

export function mockReply(question: string, lang: string): MockReply {
  const t = lang === 'en' ? text.en : text.hy;
  const q = question.trim();

  if (MEDICAL.test(q)) {
    return { content: t.medical, citations: [], referral: { kind: 'medical', urgent: true }, status: 'answered' };
  }
  if (FAITH.test(q)) {
    return { content: t.faith, citations: [faithSource], referral: null, status: 'answered' };
  }
  if (q.length < 6) {
    return { content: t.refusal, citations: [], referral: null, status: 'refused' };
  }
  const n = 1 + (q.length % 3);
  return { content: t.answer, citations: parentingSources.slice(0, n), referral: null, status: 'answered' };
}
