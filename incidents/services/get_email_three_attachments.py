from emails.models import EmailMessage
from incidents.utils import EmailNode


def get_emails_with_attachments(
    email_tree: list[EmailNode],
) -> tuple[list[EmailMessage], int]:
    """
    Рекурсивно собирает уникальные письма с вложениями из дерева писем
    и подсчитывает общее количество всех вложений (обычных и встроенных).
    """
    result: list[EmailMessage] = []
    seen_ids: set[int] = set()
    total_attachments: int = 0

    def _traverse(nodes: list[EmailNode]) -> None:
        nonlocal total_attachments

        for node in nodes:
            email = node['email']

            if email.id not in seen_ids:
                attachments = list(email.email_attachments.all())
                intext_attachments = list(email.email_intext_attachments.all())
                email_attachments_count = (
                    len(attachments) + len(intext_attachments)
                )

                if email_attachments_count > 0:
                    seen_ids.add(email.id)
                    result.append(email)
                    total_attachments += email_attachments_count

            if node['children']:
                _traverse(node['children'])

    _traverse(email_tree)
    return result, total_attachments
