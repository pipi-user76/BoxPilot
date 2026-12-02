import { StartConversation } from '../features/workspace/StartConversation';
import '../features/workspace/conversation.css';

export function WorkHomePage() {
  return <div className="conversation-landing"><StartConversation /></div>;
}
