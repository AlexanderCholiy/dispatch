from emails.models import EmailMessage
from incidents.utils import EmailNode


def get_emails_with_attachments(
    email_tree: list[EmailNode],
) -> list[EmailMessage]:
    """Рекурсивно собирает уникальные письма с вложениями из дерева писем."""
    result: list[EmailMessage] = []
    seen_ids: set[int] = set()

    def _traverse(nodes: list[EmailNode]) -> None:
        for node in nodes:
            email = node['email']

            if email.id not in seen_ids:
                has_attachments = bool(
                    email.email_attachments.all()
                    or email.email_intext_attachments.all()
                )
                if has_attachments:
                    seen_ids.add(email.id)
                    result.append(email)

            if node['children']:
                _traverse(node['children'])

    _traverse(email_tree)
    return result
