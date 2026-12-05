import { LoginScreen } from "@/components/login-screen";
import { TelegramSso } from "@/components/telegram-sso";

export default function HomePage() {
  return (
    <TelegramSso>
      <LoginScreen />
    </TelegramSso>
  );
}
