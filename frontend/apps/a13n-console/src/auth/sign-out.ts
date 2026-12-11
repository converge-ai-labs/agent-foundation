import { useMutation } from "@tanstack/react-query";
import { useNavigate } from "react-router";
import { useAuth } from "./context";

export function useSignOut() {
  const { logout } = useAuth();
  const navigate = useNavigate();
  return useMutation({
    mutationFn: async () => {
      let finished = false;
      const finish = (logoutUrl?: string) => {
        if (finished) return;
        finished = true;
        if (logoutUrl) window.location.assign(logoutUrl);
        else navigate("/login", { replace: true });
      };
      const logoutUrl = await logout(finish);
      finish(logoutUrl);
      return logoutUrl;
    },
  });
}
