import quopri
import re
from email import encoders

from django.core.files.base import ContentFile
from django.core.mail import EmailMultiAlternatives, SafeMIMEText
from django.core.mail.backends.smtp import EmailBackend
from django.core.mail.message import sanitize_address
from django.db.models import Prefetch
from django.utils import timezone
from django.utils.html import escape

from emails.models import EmailMessage, EmailMime, EmailReference

from .get_previous_email_body import get_previous_email_body

_QP_PATTERN = re.compile(r'=[0-9A-Fa-f]{2}|=\r?\n')


class Base64HtmlEmailMessage(EmailMultiAlternatives):
    """
    Отправляет text/html и text/plain в base64 вместо quoted-printable,
    чтобы SMTP-серверы не резали и не портили кириллицу при наличии вложений.
    """

    def _create_mime_attachment(self, content, mimetype):
        attachment = super()._create_mime_attachment(content, mimetype)
        if isinstance(attachment, SafeMIMEText):
            del attachment['Content-Transfer-Encoding']
            attachment.set_payload(content.encode('utf-8'))
            encoders.encode_base64(attachment)
        return attachment


class CapturingEmailBackend(EmailBackend):
    """Перехватывает и сохраняет точные байты отправленного MIME-сообщения."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.last_sent_bytes: bytes | None = None

    def _send(self, email_message):
        if not email_message.recipients():
            return False
        encoding = email_message.encoding or 'utf-8'
        from_email = sanitize_address(email_message.from_email, encoding)
        recipients = [
            sanitize_address(addr, encoding)
            for addr in email_message.recipients()
        ]
        message = email_message.message()
        self.last_sent_bytes = message.as_bytes(linesep='\r\n')
        try:
            self.connection.sendmail(
                from_email, recipients, self.last_sent_bytes
            )
        except Exception:
            if not self.fail_silently:
                raise
            return False
        return True


def _decode_if_quoted_printable(text: str) -> str:
    """
    Декодирует строку из quoted-printable,
    если в ней остались QP-последовательности.
    """
    if not text or not _QP_PATTERN.search(text):
        return text
    try:
        return quopri.decodestring(text.encode('latin-1')).decode('utf-8')
    except (UnicodeEncodeError, UnicodeDecodeError):
        return text


def send_via_django_email(
    email_msg: EmailMessage,
    smtp_user: str,
    smtp_password: str,
    smtp_host: str,
    smtp_port: int = 587,
    use_tls: bool = True,
    use_ssl: bool = False,
) -> None:
    connection = CapturingEmailBackend(
        host=smtp_host,
        port=smtp_port,
        username=smtp_user,
        password=smtp_password,
        use_tls=use_tls,
        use_ssl=use_ssl,
        fail_silently=False,
    )

    # ---------------- Подготовка цитаты ----------------
    plain_body = _decode_if_quoted_printable(email_msg.email_body or '')
    html_body_content = escape(plain_body).replace('\n', '<br>')

    prev_plain = prev_html = ''
    if email_msg.email_msg_reply_id:
        try:
            reply_to_email = EmailMessage.objects.prefetch_related(
                'email_msg_to',
                'email_msg_cc',
                Prefetch(
                    'email_references',
                    queryset=EmailReference.objects.order_by(
                        'email_msg__email_date', 'email_msg__id'
                    ),
                ),
            ).get(email_msg_id=email_msg.email_msg_reply_id)

            raw_prev_plain, raw_prev_html = get_previous_email_body(
                reply_to_email
            )
            prev_plain = _decode_if_quoted_printable(raw_prev_plain or '')
            prev_html = _decode_if_quoted_printable(raw_prev_html or '')

            plain_body = f'{plain_body}\n{prev_plain}'
            html_body_content = f'{html_body_content}{prev_html}'
        except EmailMessage.DoesNotExist:
            pass

    full_html = (
        '<!DOCTYPE html>'
        '<html><head><meta charset="utf-8"></head>'
        f'<body>{html_body_content}</body></html>'
    )

    to_list = [
        obj.email_to
        for obj in getattr(
            email_msg, '_prefetched_email_msg_to', email_msg.email_msg_to.all()
        )
    ]
    cc_list = [
        obj.email_to
        for obj in getattr(
            email_msg, '_prefetched_email_msg_cc', email_msg.email_msg_cc.all()
        )
    ]

    message = Base64HtmlEmailMessage(
        subject=email_msg.email_subject or '',
        body=plain_body,
        from_email=email_msg.email_from,
        to=to_list,
        cc=cc_list,
        connection=connection,
    )
    message.encoding = 'utf-8'

    message.extra_headers['Message-ID'] = email_msg.email_msg_id

    if email_msg.email_msg_reply_id:
        message.extra_headers['In-Reply-To'] = email_msg.email_msg_reply_id

    references_qs = getattr(
        email_msg,
        '_prefetched_email_references',
        email_msg.email_references.all(),
    )
    references = list(
        references_qs.values_list('email_msg_references', flat=True)
    )
    if email_msg.email_msg_reply_id:
        references = [
            r for r in references if r != email_msg.email_msg_reply_id
        ]
        references.append(email_msg.email_msg_reply_id)

    if references:
        message.extra_headers['References'] = ' '.join(references)

    attachments = getattr(
        email_msg,
        '_prefetched_email_attachments',
        email_msg.email_attachments.all(),
    )
    intext_attachments = getattr(
        email_msg,
        '_prefetched_email_intext_attachments',
        email_msg.email_intext_attachments.all(),
    )

    for attachment in attachments:
        if attachment.file_url:
            message.attach_file(attachment.file_url.path)

    for attachment in intext_attachments:
        if attachment.file_url:
            message.attach_file(attachment.file_url.path)

    message.attach_alternative(full_html, 'text/html')

    # Отправляем письмо (внутри CapturingEmailBackend сохраняются точные байты)
    message.send(fail_silently=False)
    parsed_date = timezone.now()

    raw_mime_bytes = connection.last_sent_bytes or message.message().as_bytes()

    mime_instance, _ = EmailMime.objects.get_or_create(email_msg=email_msg)

    safe_msgid = (
        email_msg.email_msg_id.strip('<>')
        .replace('/', '_')
        .replace('\\', '_')
    )
    file_name = f'{safe_msgid}.eml'

    mime_instance.file_url.save(
        file_name,
        ContentFile(raw_mime_bytes),
        save=True,
    )

    email_msg.email_date = parsed_date
    email_msg.save(update_fields=['email_date'])
