import { useEffect, useState } from "react";
import { formatClockParts } from "./formatters.ts";

export interface ClockPanelProps {
  /** Optional injected initial clock timestamp for deterministic tests; live browser omits this. */
  initialNow?: Date;
}

export function ClockPanel({ initialNow }: ClockPanelProps) {
  const [now, setNow] = useState<Date>(() => initialNow ?? new Date());

  useEffect(() => {
    if (initialNow !== undefined) {
      return undefined;
    }
    setNow(new Date());
    const intervalId = globalThis.setInterval(() => {
      setNow(new Date());
    }, 1000);
    return () => {
      globalThis.clearInterval(intervalId);
    };
  }, [initialNow]);

  const parts = formatClockParts(now);

  return (
    <section className="hg-clock-panel" aria-label="Current local date and time">
      <div className="hg-clock-body">
        <div className="hg-clock-time-block">
          <div className="hg-clock-digits" aria-live="off">
            <span className="hg-clock-main">{parts.timeMain}</span>
            <span className="hg-clock-seconds" aria-hidden="true">
              :{parts.seconds}
            </span>
          </div>
          <div className="hg-clock-period">{parts.dayPeriod}</div>
        </div>

        <div className="hg-clock-meta">
          <p className="hg-clock-date">{parts.dateLabel}</p>
          <div className="hg-clock-tz">
            <span className="hg-clock-tz-dot" aria-hidden="true" />
            <span>{parts.timezoneLabel}</span>
          </div>
        </div>
      </div>
    </section>
  );
}
