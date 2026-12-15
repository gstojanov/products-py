from rest_framework.pagination import PageNumberPagination


class StandardPagination(PageNumberPagination):
    """?page=<n>&page_size=<n>; 10 per page by default, at most 100."""
    page_size = 10
    page_size_query_param = 'page_size'
    max_page_size = 100
