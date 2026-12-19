import { expect, it } from "vitest";
import { i18n } from "../i18n";
import { describeCron, relativeFireTime } from "./format";

it.each([
  ["*/15 * * * *", "Every 15 minutes"],
  ["* * * * *", "Every minute"],
  ["0 */2 * * *", "Every 2 hours"],
  ["0 * * * *", "Every hour"],
  ["30 * * * *", "Hourly at :30"],
  ["5 * * * *", "Hourly at :05"],
  ["0 9 * * *", "Daily at 9:00 AM"],
  ["  0  9  *  *  1-5 ", "Weekdays at 9:00 AM"],
  ["0 9 * * 0,6", "Weekends at 9:00 AM"],
  ["0 9 * * 6,0", "Weekends at 9:00 AM"],
  ["0 9 * * 6,7", "Weekends at 9:00 AM"],
  ["0 9 * * 7", "Sundays at 9:00 AM"],
  ["30 15 * * 5", "Fridays at 3:30 PM"],
  ["0 9 * * 1,3,5", "Mon, Wed, Fri at 9:00 AM"],
  ["0 9 1 * *", "Monthly on day 1 at 9:00 AM"],
])(
  "describes %s without converting its local clock time",
  (expression, label) => {
    expect(describeCron(expression, "en", i18n.getFixedT("en"))).toBe(label);
  },
);

it.each([
  "0 9 1 * 5",
  "0 9 * 1 *",
  "0 9 * * 2-4",
  "*/7 * * * *",
  "0 */5 * * *",
  "0 29 * * *",
  "0 9 * * * *",
])("leaves complex or invalid rule %s to the raw expression", (expression) => {
  expect(describeCron(expression, "en", i18n.getFixedT("en"))).toBeNull();
});

it.each([
  ["zh-CN", "工作日 9:00", "每逢星期五 15:30"],
  ["hi", "कार्यदिवसों में 9:00 am पर", "हर शुक्रवार 3:30 pm पर"],
])(
  "uses the %s translations and time format",
  async (locale, weekdays, friday) => {
    await i18n.loadLanguages(locale);
    const t = i18n.getFixedT(locale);
    expect(describeCron("0 9 * * 1-5", locale, t)).toBe(weekdays);
    expect(describeCron("30 15 * * 5", locale, t)).toBe(friday);
  },
);

it("formats future relative fire times across locales and omits past instants", () => {
  const now = Date.UTC(2026, 11, 14, 12, 0, 0);
  const inThreeHours = new Date(now + 3 * 3600 * 1000).toISOString();
  const inPast = new Date(now - 60 * 1000).toISOString();
  expect(relativeFireTime(inThreeHours, "en", now)).toBe("in 3 hours");
  expect(relativeFireTime(inThreeHours, "zh-CN", now)).toBe("3小时后");
  expect(relativeFireTime(inThreeHours, "hi", now)).toBe("3 घंटे में");
  expect(relativeFireTime(inPast, "en", now)).toBeNull();
});
