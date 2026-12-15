import { createContext, useState, useContext } from 'react';

const SearchContext = createContext({
    searchQuery: '',
    setSearchQuery: () => { }
});

export function SearchProvider({ children }) {
    const [searchQuery, setSearchQuery] = useState('');

    return (
        <SearchContext.Provider value={{ searchQuery, setSearchQuery }}>
            {children}
        </SearchContext.Provider>
    );
}

export function useSearch() {
    return useContext(SearchContext);
}
