import QRCode from 'qrcode';

export async function generateQrDataUrl(text: string): Promise<string> {
  if (!text) return '';
  return QRCode.toDataURL(text, {
    width: 196,
    margin: 1,
    color: {
      dark: '#1c1917',
      light: '#ffffff',
    },
  });
}
