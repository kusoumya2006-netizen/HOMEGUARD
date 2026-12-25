/** Region-aware formatting and defaults supporting Japan and India households. */

export type HouseholdRegion = "JP" | "IN";
export type SupportedLocale = "en" | "ja" | "hi" | "ta";
export type SupportedCurrency = "JPY" | "INR";
export type TemperatureUnit = "C" | "F";

export interface RegionalProfile {
  region: HouseholdRegion;
  label: string;
  locale: SupportedLocale;
  currency: SupportedCurrency;
  timezone: string;
  temperatureUnit: TemperatureUnit;
  dateFormatLocale: string;
}

export const REGIONAL_PROFILES: Readonly<Record<HouseholdRegion, RegionalProfile>> = {
  JP: {
    region: "JP",
    label: "Japan",
    locale: "en",
    currency: "JPY",
    timezone: "Asia/Tokyo",
    temperatureUnit: "C",
    dateFormatLocale: "ja-JP",
  },
  IN: {
    region: "IN",
    label: "India",
    locale: "en",
    currency: "INR",
    timezone: "Asia/Kolkata",
    temperatureUnit: "C",
    dateFormatLocale: "en-IN",
  },
};

export function formatRegionalCurrency(amount: number, currency: SupportedCurrency): string {
  const locale = currency === "JPY" ? "ja-JP" : "en-IN";
  return new Intl.NumberFormat(locale, {
    style: "currency",
    currency,
    maximumFractionDigits: currency === "JPY" ? 0 : 2,
  }).format(amount);
}

export function formatRegionalTemperature(
  valueCelsius: number,
  unit: TemperatureUnit = "C",
): string {
  if (unit === "F") {
    const f = Math.round(((valueCelsius * 9) / 5 + 32) * 10) / 10;
    return `${f}°F`;
  }
  return `${Math.round(valueCelsius * 10) / 10}°C`;
}

export function formatRegionalDate(
  isoDate: string,
  profile: RegionalProfile,
): string {
  const parsed = new Date(isoDate);
  if (Number.isNaN(parsed.getTime())) {
    return isoDate;
  }
  return parsed.toLocaleDateString(profile.dateFormatLocale, {
    timeZone: profile.timezone,
    year: "numeric",
    month: "short",
    day: "numeric",
  });
}
