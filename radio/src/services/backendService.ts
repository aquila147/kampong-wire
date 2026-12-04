import { AppConfig, Programme, CheckIn, Heartbeat, TalkBack } from '../types';

class BackendService {
  private baseUrl: string;
  private authToken: string | null;

  constructor(config: AppConfig) {
    this.baseUrl = config.backendUrl;
    this.authToken = config.authToken || null;
  }

  private getHeaders(): HeadersInit {
    const headers: HeadersInit = {
      'Content-Type': 'application/json',
    };
    if (this.authToken) {
      headers['Authorization'] = `Bearer ${this.authToken}`;
    }
    return headers;
  }

  async getProgramme(): Promise<Programme> {
    const response = await fetch(`${this.baseUrl}/api/programme`, {
      headers: this.getHeaders(),
    });
    if (!response.ok) {
      throw new Error(`Failed to fetch programme: ${response.statusText}`);
    }
    return response.json();
  }

  async sendCheckIn(checkIn: CheckIn): Promise<void> {
    const response = await fetch(`${this.baseUrl}/api/checkin`, {
      method: 'POST',
      headers: this.getHeaders(),
      body: JSON.stringify(checkIn),
    });
    if (!response.ok) {
      throw new Error(`Failed to send check-in: ${response.statusText}`);
    }
  }

  async sendHeartbeat(heartbeat: Heartbeat): Promise<void> {
    const response = await fetch(`${this.baseUrl}/api/heartbeat`, {
      method: 'POST',
      headers: this.getHeaders(),
      body: JSON.stringify(heartbeat),
    });
    if (!response.ok) {
      throw new Error(`Failed to send heartbeat: ${response.statusText}`);
    }
  }

  async sendTalkBack(talkBack: TalkBack): Promise<void> {
    const formData = new FormData();
    formData.append('audio', talkBack.audioBlob, 'talkback.m4a');
    formData.append('timestamp', talkBack.timestamp);
    formData.append('deviceId', talkBack.deviceId);
    formData.append('duration', talkBack.duration.toString());

    const headers: HeadersInit = {};
    if (this.authToken) {
      headers['Authorization'] = `Bearer ${this.authToken}`;
    }

    const response = await fetch(`${this.baseUrl}/api/talkback`, {
      method: 'POST',
      headers,
      body: formData,
    });
    if (!response.ok) {
      throw new Error(`Failed to send talk-back: ${response.statusText}`);
    }
  }
}

export { BackendService };
export default BackendService;
