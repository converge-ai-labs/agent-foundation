import { useTranslation } from "react-i18next";
import { StatePill } from "../../shared/feedback";

import { environmentState, type EnvironmentStateInput } from "./instance-state";

export function EnvironmentStatus({
  environment,
}: {
  environment: EnvironmentStateInput;
}) {
  const { t } = useTranslation();
  return <StatePill {...environmentState(environment, t)} />;
}
